import os
import sys
import streamlit as st
import pandas as pd
from typing import Dict, Any, List

from link_resolver import guess_address_from_url, looks_like_url
from underwriting import DealInputs, run_underwriting
from ai_memo import generate_investment_memo
from storage import (
    save_report, list_reports, read_report,
    upsert_template, list_templates, delete_template,
    add_watchlist, list_watchlist, delete_watchlist, update_watchlist,
    save_alert_run, list_alert_runs, read_alert_run
)
from templates import BUILTIN_TEMPLATES, normalize_template
from styles import HIGH_CONTRAST_CSS

st.set_page_config(page_title="AIRE Link→Grade", page_icon="🏠", layout="wide")
st.markdown(HIGH_CONTRAST_CSS, unsafe_allow_html=True)

st.markdown("""
<div class="header">
  <div>
    <div class="title">AIRE Link→Grade</div>
    <div class="subtitle">Paste link(s) → auto-resolve → pull records (optional) → grade instantly • Batch • Templates • Alerts</div>
  </div>
  <div class="pill">PRO</div>
</div>
""", unsafe_allow_html=True)

# ---------- Secrets ----------
RENTCAST_APIKEY = st.secrets.get("RENTCAST_APIKEY", "")
ESTATED_TOKEN = st.secrets.get("ESTATED_TOKEN", "")
ATTOM_APIKEY = st.secrets.get("ATTOM_APIKEY", "")
OPENAI_API_KEY = st.secrets.get("OPENAI_API_KEY", "")

import rentcast as rc
import estated as es
import attom as at

# ---------- Data pulling (best-effort) ----------
def infer_last_sale(payload: dict):
    if not payload or not isinstance(payload, dict):
        return None, None
    price = None
    for k in ["lastSalePrice","last_sale_price","salePrice","last_sale_amount"]:
        v = payload.get(k)
        if isinstance(v, (int,float)) and v > 0:
            price = float(v)
            break
    date = payload.get("lastSaleDate") or payload.get("last_sale_date") or payload.get("saleDate") or payload.get("lastSaleRecordingDate")
    return price, date

def pull_property_data(address: str):
    notes = []
    out: Dict[str, Any] = {}

    if RENTCAST_APIKEY:
        v = rc.value_avm(RENTCAST_APIKEY, address)
        r = rc.rent_avm(RENTCAST_APIKEY, address)
        pr = rc.property_record(RENTCAST_APIKEY, address)

        if isinstance(v, dict):
            out["price"] = out.get("price") or v.get("price") or v.get("value") or v.get("estimatedValue")
            out["rentcast_value_raw"] = v
            notes.append("RentCast value AVM")
        if isinstance(r, dict):
            out["monthly_rent"] = out.get("monthly_rent") or r.get("rent") or r.get("estimatedRent")
            out["rentcast_rent_raw"] = r
            notes.append("RentCast rent AVM")
        if isinstance(pr, dict):
            lsp, lsd = infer_last_sale(pr)
            out["last_sale_price"] = out.get("last_sale_price") or lsp
            out["last_sale_date"] = out.get("last_sale_date") or lsd
            out["rentcast_property_raw"] = pr
            notes.append("RentCast property record")

    if ESTATED_TOKEN:
        j = es.property_lookup(ESTATED_TOKEN, address)
        if isinstance(j, dict):
            cand = j.get("data") or j.get("property") or j
            if isinstance(cand, dict):
                out["price"] = out.get("price") or cand.get("market_value") or cand.get("avm") or cand.get("value")
                lsp, lsd = infer_last_sale(cand)
                out["last_sale_price"] = out.get("last_sale_price") or lsp
                out["last_sale_date"] = out.get("last_sale_date") or lsd
            out["estated_raw"] = j
            notes.append("Estated property lookup")

    if ATTOM_APIKEY:
        j = at.property_detail(ATTOM_APIKEY, address)
        if isinstance(j, dict):
            cand = j.get("property") or j.get("data") or j
            if isinstance(cand, dict):
                lsp, lsd = infer_last_sale(cand)
                out["last_sale_price"] = out.get("last_sale_price") or lsp
                out["last_sale_date"] = out.get("last_sale_date") or lsd
            out["attom_raw"] = j
            notes.append("ATTOM property detail")

    out["notes"] = notes
    return out

# ---------- Templates ----------
def all_templates() -> List[Dict[str, Any]]:
    user = list_templates()
    out = [{"id": f"builtin::{k}", "name": k, "template": normalize_template(v), "builtin": True} for k,v in BUILTIN_TEMPLATES.items()]
    for t in user:
        out.append({"id": f"user::{t['id']}", "name": t["name"], "template": normalize_template(t["template"]), "builtin": False})
    return out

def apply_template_to_inputs(t: Dict[str, Any], price: float, rent: float, exp: float) -> Dict[str, Any]:
    # If expenses not provided, estimate from rent using template default
    defaults = (t.get("defaults") or {})
    exp_pct = float(defaults.get("monthly_expenses_pct_of_rent", 0.45))
    exp_est = exp if exp and exp > 0 else (rent * exp_pct if rent and rent > 0 else 0.0)
    return {
        "vacancy_rate": float(t.get("vacancy_rate", 0.08)),
        "down_payment_pct": float(t.get("down_payment_pct", 20.0)),
        "interest_rate_pct": float(t.get("interest_rate_pct", 7.25)),
        "term_years": int(t.get("term_years", 30)),
        "hold_years": int(t.get("hold_years", 7)),
        "rent_growth": float(t.get("rent_growth", 0.03)),
        "expense_growth": float(t.get("expense_growth", 0.03)),
        "appreciation": float(t.get("appreciation", 0.03)),
        "sale_cost_pct": float(t.get("sale_cost_pct", 0.07)),
        "use_exit_cap": bool(t.get("use_exit_cap", False)),
        "exit_cap_rate": float(t.get("exit_cap_rate", 0.065)),
        "price": price if price and price > 0 else None,
        "monthly_rent": rent if rent and rent > 0 else None,
        "monthly_expenses": exp_est if exp_est and exp_est > 0 else None,
    }

# ---------- Common run function ----------
def run_one(raw: str, template: Dict[str, Any], manual: Dict[str, Any], use_auto: bool, use_ai: bool):
    raw = (raw or "").strip()
    if not raw:
        return None

    if looks_like_url(raw):
        resolved = guess_address_from_url(raw)
        addr = resolved.address_guess
        domain = resolved.domain
        notes = resolved.notes
        if not addr:
            # Can't parse; require address in manual dict
            addr = manual.get("address_override")
        if not addr:
            return {"error": "Could not parse address from link. Paste an address for this row.", "raw": raw}
    else:
        addr = raw
        domain = ""
        notes = ""

    pulled = {}
    if use_auto:
        pulled = pull_property_data(addr)

    price = manual.get("price", 0.0) or 0.0
    rent = manual.get("rent", 0.0) or 0.0
    exp  = manual.get("exp", 0.0) or 0.0

    # Manual overrides win, otherwise pulled
    final_price = price if price > 0 else pulled.get("price")
    final_rent  = rent if rent > 0 else pulled.get("monthly_rent")
    final_exp   = exp if exp > 0 else pulled.get("monthly_expenses")

    merged = apply_template_to_inputs(template, final_price or 0.0, final_rent or 0.0, final_exp or 0.0)

    i = DealInputs(
        address=addr,
        listing_url=raw if looks_like_url(raw) else "",
        price=float(merged["price"]) if merged["price"] else None,
        monthly_rent=float(merged["monthly_rent"]) if merged["monthly_rent"] else None,
        monthly_expenses=float(merged["monthly_expenses"]) if merged["monthly_expenses"] else None,
        vacancy_rate=float(merged["vacancy_rate"]),
        down_payment_pct=float(merged["down_payment_pct"]),
        interest_rate_pct=float(merged["interest_rate_pct"]),
        term_years=int(merged["term_years"]),
        last_sale_price=(float(pulled.get("last_sale_price")) if pulled.get("last_sale_price") else None),
        last_sale_date=(str(pulled.get("last_sale_date")) if pulled.get("last_sale_date") else None),
        hold_years=int(merged["hold_years"]),
        rent_growth=float(merged["rent_growth"]),
        expense_growth=float(merged["expense_growth"]),
        appreciation=float(merged["appreciation"]),
        sale_cost_pct=float(merged["sale_cost_pct"]),
        use_exit_cap=bool(merged["use_exit_cap"]),
        exit_cap_rate=float(merged["exit_cap_rate"]),
    )

    out = run_underwriting(i)

    memo = None
    if use_ai and OPENAI_API_KEY:
        memo = generate_investment_memo(out.narrative_seed, OPENAI_API_KEY)

    payload = {
        "inputs": i.__dict__,
        "outputs": {
            "score": out.score,
            "grade": out.grade,
            "verdict": out.verdict,
            "confidence": out.confidence,
            "metrics": out.metrics,
            "flags": out.flags,
            "memo": memo
        },
        "sources": pulled.get("notes", []),
        "raw_provider_payloads_present": {
            "rentcast_value_raw": bool(pulled.get("rentcast_value_raw")),
            "rentcast_rent_raw": bool(pulled.get("rentcast_rent_raw")),
            "rentcast_property_raw": bool(pulled.get("rentcast_property_raw")),
            "estated_raw": bool(pulled.get("estated_raw")),
            "attom_raw": bool(pulled.get("attom_raw")),
        }
    }
    rid = save_report(addr, i.listing_url, out.grade, out.score, out.confidence, payload)

    return {
        "address": addr,
        "url": raw if looks_like_url(raw) else "",
        "grade": out.grade,
        "score": out.score,
        "confidence": out.confidence,
        "verdict": out.verdict,
        "cap_rate": out.metrics.get("CapRate"),
        "coc": out.metrics.get("CoC"),
        "dscr": out.metrics.get("DSCR"),
        "irr": out.metrics.get("IRR"),
        "price": i.price,
        "rent": i.monthly_rent,
        "expenses": i.monthly_expenses,
        "last_sale_price": i.last_sale_price,
        "price_change_pct": out.metrics.get("PriceChangePct"),
        "sources": ", ".join(pulled.get("notes", [])) if pulled.get("notes") else "Manual / none",
        "report_id": rid,
        "memo": memo,
        "domain": domain,
        "parse_notes": notes,
        "flags": "; ".join(out.flags[:6]) if out.flags else "",
        "payload": payload
    }

# ---------- Navigation ----------
page = st.sidebar.radio("Navigate", ["Link→Grade", "Batch Screener", "Templates", "Alerts", "Reports", "Settings"], index=0)

# Template selection (global)
templates = all_templates()
template_names = [t["name"] for t in templates]
default_idx = template_names.index("Long-Term Rental (LTR)") if "Long-Term Rental (LTR)" in template_names else 0
chosen_name = st.sidebar.selectbox("Strategy template", template_names, index=default_idx)
chosen_template = next(t for t in templates if t["name"] == chosen_name)["template"]

use_auto_global = st.sidebar.checkbox("Auto-pull property data", value=True)
use_ai_global = st.sidebar.checkbox("AI memo (optional)", value=bool(OPENAI_API_KEY))

# ---------- Settings ----------
if page == "Settings":
    st.markdown('<div class="card">', unsafe_allow_html=True)
    st.markdown("### Settings / Health")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("RentCast", "✅" if RENTCAST_APIKEY else "—")
    c2.metric("Estated", "✅" if ESTATED_TOKEN else "—")
    c3.metric("ATTOM", "✅" if ATTOM_APIKEY else "—")
    c4.metric("AI Memo", "✅" if OPENAI_API_KEY else "—")
    st.info("Tip: Start with RENTCAST_APIKEY. It gives the best auto-fill experience.")
    st.markdown("</div>", unsafe_allow_html=True)

# ---------- Reports ----------
elif page == "Reports":
    st.markdown('<div class="card">', unsafe_allow_html=True)
    st.markdown("### Saved Reports")
    rows = list_reports(80)
    if not rows:
        st.info("No reports saved yet.")
        st.stop()
    df = pd.DataFrame(rows)
    st.dataframe(df, use_container_width=True, hide_index=True)
    rid = st.number_input("Open report by ID", min_value=0, value=0, step=1)
    if rid:
        payload = read_report(int(rid))
        if payload:
            st.json(payload)
        else:
            st.warning("Report not found.")
    st.markdown("</div>", unsafe_allow_html=True)

# ---------- Templates Manager ----------
elif page == "Templates":
    st.markdown('<div class="card">', unsafe_allow_html=True)
    st.markdown("### Templates")
    st.caption("Use built-ins, or create your own strategy presets. These control default underwriting assumptions.")
    built = pd.DataFrame([{"name": k, **normalize_template(v)} for k,v in BUILTIN_TEMPLATES.items()])
    with st.expander("Built-in templates", expanded=False):
        st.dataframe(built, use_container_width=True, hide_index=True)

    user = list_templates()
    if user:
        udf = pd.DataFrame([{"id": t["id"], "name": t["name"], **t["template"]} for t in user])
        st.markdown("#### Your templates")
        st.dataframe(udf, use_container_width=True, hide_index=True)
        del_id = st.number_input("Delete template by ID", min_value=0, value=0, step=1)
        if del_id and st.button("Delete template", use_container_width=True):
            delete_template(int(del_id))
            st.success("Deleted. Reload the page.")
    else:
        st.info("No custom templates yet. Create one below.")

    st.markdown("#### Create / save template")
    name = st.text_input("Template name", value="My Strategy")
    c1, c2, c3 = st.columns(3)
    vacancy = c1.slider("Vacancy (%)", 0, 30, int(chosen_template.get("vacancy_rate",0.08)*100), 1) / 100.0
    down = c2.slider("Down payment (%)", 0, 100, int(chosen_template.get("down_payment_pct",20)), 1)
    rate = c3.number_input("Interest rate (%)", 0.0, 30.0, float(chosen_template.get("interest_rate_pct",7.25)), 0.05)
    c4, c5, c6 = st.columns(3)
    term = c4.number_input("Term (years)", 1, 40, int(chosen_template.get("term_years",30)), 1)
    hold = c5.number_input("Hold (years)", 1, 20, int(chosen_template.get("hold_years",7)), 1)
    sale_cost = c6.slider("Sale cost (%)", 0, 15, int(chosen_template.get("sale_cost_pct",0.07)*100), 1) / 100.0
    c7, c8, c9 = st.columns(3)
    rg = c7.slider("Rent growth (%)", 0, 12, int(chosen_template.get("rent_growth",0.03)*100), 1) / 100.0
    eg = c8.slider("Expense growth (%)", 0, 12, int(chosen_template.get("expense_growth",0.03)*100), 1) / 100.0
    appr = c9.slider("Appreciation (%)", 0, 15, int(chosen_template.get("appreciation",0.03)*100), 1) / 100.0

    exp_pct = st.slider("If expenses missing, estimate as % of rent", 0, 80, 45, 1) / 100.0

    if st.button("Save template", type="primary", use_container_width=True):
        tid = upsert_template(name, {
            "vacancy_rate": vacancy,
            "down_payment_pct": float(down),
            "interest_rate_pct": float(rate),
            "term_years": int(term),
            "hold_years": int(hold),
            "rent_growth": rg,
            "expense_growth": eg,
            "appreciation": appr,
            "sale_cost_pct": sale_cost,
            "use_exit_cap": False,
            "exit_cap_rate": 0.065,
            "defaults": {"monthly_expenses_pct_of_rent": exp_pct}
        })
        st.success(f"Saved template #{tid}.")
    st.markdown("</div>", unsafe_allow_html=True)

# ---------- Alerts ----------
elif page == "Alerts":
    st.markdown('<div class="card">', unsafe_allow_html=True)
    st.markdown("### Watchlist & Alerts")
    st.caption("Add properties to a watchlist with targets. Run a scan to see which deals now hit your thresholds.")

    wl = list_watchlist()
    st.markdown("#### Add to watchlist")
    c1, c2 = st.columns([2,1])
    addr_or_link = c1.text_input("Address or link", placeholder="123 Main St... or https://...")
    notes = c2.text_input("Notes", placeholder="Why you care")
    c3, c4, c5 = st.columns(3)
    tgt_grade = c3.selectbox("Target grade", ["A","B","C","D"], index=1)
    tgt_score = c4.slider("Target score", 50, 99, 80, 1)
    use_template_for_watch = c5.checkbox("Use current template for alerts", value=True)

    if st.button("Add watchlist item", type="primary", use_container_width=True):
        raw = addr_or_link.strip()
        if not raw:
            st.error("Paste an address or link.")
        else:
            if looks_like_url(raw):
                res = guess_address_from_url(raw)
                addr = res.address_guess or raw
                url = raw
            else:
                addr = raw
                url = ""
            add_watchlist(addr, url, tgt_grade, float(tgt_score), notes)
            st.success("Added to watchlist.")

    st.divider()
    st.markdown("#### Watchlist")
    if wl:
        wdf = pd.DataFrame(wl)
        st.dataframe(wdf, use_container_width=True, hide_index=True)
        del_id = st.number_input("Delete watchlist item by ID", min_value=0, value=0, step=1)
        if del_id and st.button("Delete watchlist item", use_container_width=True):
            delete_watchlist(int(del_id))
            st.success("Deleted. Reload page.")
    else:
        st.info("Watchlist is empty. Add a property above.")

    st.divider()
    st.markdown("#### Run alert scan")
    if st.button("Scan watchlist now", use_container_width=True):
        if not wl:
            st.warning("Add watchlist items first.")
        else:
            hits = []
            results = []
            with st.spinner("Scanning watchlist…"):
                for item in wl:
                    raw = item["url"] if item["url"] else item["address"]
                    manual = {"price": 0.0, "rent": 0.0, "exp": 0.0, "address_override": item["address"]}
                    tmpl = chosen_template if use_template_for_watch else normalize_template(BUILTIN_TEMPLATES["Long-Term Rental (LTR)"])
                    r = run_one(raw, tmpl, manual, use_auto_global, False)
                    if not r or r.get("error"):
                        continue
                    hit = int((r["score"] >= float(item["target_score"])) and (r["grade"] <= item["target_grade"]))
                    # grade order: A best. We'll map via rank.
                    rank = {"A":4,"B":3,"C":2,"D":1,"F":0}
                    hit = int((r["score"] >= float(item["target_score"])) and (rank.get(r["grade"],0) >= rank.get(item["target_grade"],0)))
                    save_alert_run(item["id"], r["address"], r["url"], r["grade"], r["score"], r["confidence"], hit, r["payload"])
                    r["watchlist_id"] = item["id"]
                    r["target_grade"] = item["target_grade"]
                    r["target_score"] = item["target_score"]
                    r["hit"] = "✅" if hit else ""
                    results.append(r)
                    if hit:
                        hits.append(r)

            rdf = pd.DataFrame(results)
            if not rdf.empty:
                cols = ["hit","watchlist_id","address","grade","score","confidence","verdict","cap_rate","coc","dscr","irr","sources","flags","report_id"]
                cols = [c for c in cols if c in rdf.columns]
                st.dataframe(rdf[cols].sort_values(["hit","score"], ascending=[False, False]), use_container_width=True, hide_index=True)
                st.download_button("Download scan CSV", rdf.to_csv(index=False).encode("utf-8"), "alert_scan.csv", "text/csv", use_container_width=True)
            if hits:
                st.success(f"{len(hits)} watchlist items hit your threshold.")
            else:
                st.info("No hits this scan.")

    st.divider()
    st.markdown("#### Alert run history")
    hist = list_alert_runs(80)
    if hist:
        hdf = pd.DataFrame(hist)
        st.dataframe(hdf, use_container_width=True, hide_index=True)
        rid = st.number_input("Open alert run payload by ID", min_value=0, value=0, step=1, key="alert_open")
        if rid:
            st.json(read_alert_run(int(rid)))
    else:
        st.caption("No alert runs yet.")
    st.markdown("</div>", unsafe_allow_html=True)

# ---------- Batch Screener ----------
elif page == "Batch Screener":
    st.markdown('<div class="card">', unsafe_allow_html=True)
    st.markdown("### Batch Screener")
    st.caption("Paste multiple listing links or addresses (one per line). We'll auto-resolve + grade + rank them.")

    bulk = st.text_area("Links/addresses (one per line)", height=220, placeholder="https://www.zillow.com/homedetails/...\n123 Main St, City, ST 12345\n...")
    c1, c2, c3 = st.columns(3)
    max_rows = c1.number_input("Max rows", 1, 200, 50, 1)
    use_ai = c2.checkbox("AI memo for top 5 only", value=False)
    run = c3.button("Run batch", type="primary", use_container_width=True)

    if run:
        lines = [l.strip() for l in (bulk or "").splitlines() if l.strip()]
        lines = lines[:int(max_rows)]
        if not lines:
            st.error("Paste at least one line.")
            st.stop()
        results = []
        errors = []
        with st.spinner("Grading batch…"):
            for raw in lines:
                r = run_one(raw, chosen_template, {"price":0.0,"rent":0.0,"exp":0.0,"address_override":None}, use_auto_global, False)
                if not r or r.get("error"):
                    errors.append({"raw": raw, "error": (r or {}).get("error","Unknown error")})
                    continue
                results.append(r)

        if errors:
            st.warning(f"{len(errors)} rows could not be resolved (usually link → address parse). Add addresses for those rows.")
            st.dataframe(pd.DataFrame(errors), use_container_width=True, hide_index=True)

        df = pd.DataFrame(results)
        if df.empty:
            st.error("No successful rows. Try pasting addresses (one-line) for best results.")
            st.stop()

        # sort by score desc, confidence desc
        df_sorted = df.sort_values(["score","confidence"], ascending=[False, False])

        cols = ["address","grade","score","confidence","verdict","cap_rate","coc","dscr","irr","price","rent","expenses","sources","flags","report_id"]
        cols = [c for c in cols if c in df_sorted.columns]
        st.dataframe(df_sorted[cols], use_container_width=True, hide_index=True)
        st.download_button("Download ranked CSV", df_sorted.to_csv(index=False).encode("utf-8"), "ranked_deals.csv", "text/csv", use_container_width=True)

        # Optional AI memos for top 5
        if use_ai and OPENAI_API_KEY:
            st.divider()
            st.markdown("### AI Memos (Top 5)")
            top = df_sorted.head(5).to_dict("records")
            for row in top:
                st.markdown(f"#### {row['address']} — {row['grade']} ({row['score']:.1f})")
                memo = row.get("memo")
                if not memo:
                    memo = generate_investment_memo(row["payload"]["outputs"]["metrics"] if isinstance(row.get("payload"), dict) else {}, OPENAI_API_KEY)
                st.write(memo or "AI memo unavailable.")
    st.markdown("</div>", unsafe_allow_html=True)

# ---------- Link→Grade ----------
else:
    left, right = st.columns([1.2, 1.0], gap="large")

    with left:
        st.markdown('<div class="card">', unsafe_allow_html=True)
        st.markdown("### 1) Paste a listing link OR an address")
        link_or_addr = st.text_input("Link or address", placeholder="https://www.zillow.com/homedetails/... or 123 Main St, City, ST 12345")

        st.markdown("### 2) Strategy assumptions (from template)")
        t = chosen_template
        c1, c2, c3 = st.columns(3)
        down = c1.slider("Down payment (%)", 0, 100, int(t.get("down_payment_pct",20)), 1)
        rate = c2.number_input("Interest rate (%)", 0.0, 30.0, float(t.get("interest_rate_pct",7.25)), 0.05)
        term = c3.number_input("Term (years)", 1, 40, int(t.get("term_years",30)), 1)

        c4, c5, c6 = st.columns(3)
        vacancy = c4.slider("Vacancy (%)", 0, 30, int(t.get("vacancy_rate",0.08)*100), 1) / 100.0
        hold = c5.number_input("Hold years", 1, 20, int(t.get("hold_years",7)), 1)
        appr = c6.slider("Appreciation (%)", 0, 15, int(t.get("appreciation",0.03)*100), 1) / 100.0

        st.caption("Tip: If you don’t know expenses, we’ll estimate them from rent using the template default.")

        st.markdown("### 3) Manual overrides (optional)")
        price = st.number_input("Price ($)", 0.0, 50_000_000.0, 0.0, 1000.0)
        rent = st.number_input("Monthly rent ($)", 0.0, 1_000_000.0, 0.0, 50.0)
        exp = st.number_input("Monthly expenses ($)", 0.0, 1_000_000.0, 0.0, 50.0)

        run = st.button("Run Link→Grade", type="primary", use_container_width=True)
        st.markdown("</div>", unsafe_allow_html=True)

    with right:
        st.markdown('<div class="card">', unsafe_allow_html=True)
        st.markdown("### Output")
        if run:
            # override template with edits in the left column
            template = dict(chosen_template)
            template.update({
                "down_payment_pct": float(down),
                "interest_rate_pct": float(rate),
                "term_years": int(term),
                "vacancy_rate": float(vacancy),
                "hold_years": int(hold),
                "appreciation": float(appr),
            })

            r = run_one(link_or_addr, template, {"price":price, "rent":rent, "exp":exp, "address_override":None}, use_auto_global, use_ai_global)
            if not r:
                st.error("Paste a link or address.")
                st.stop()
            if r.get("error"):
                st.error(r["error"])
                st.stop()

            k1, k2, k3 = st.columns(3)
            k1.metric("Grade", r["grade"])
            k2.metric("Score", f"{r['score']:.1f}/100")
            k3.metric("Confidence", f"{int(r['confidence']*100)}%")

            st.markdown("#### Verdict")
            st.write(f"**{r['verdict']}**")

            st.markdown("#### Key metrics")
            def pct(x):
                return f"{x*100:.2f}%" if isinstance(x,(int,float)) else "—"
            st.write(f"- **Cap rate:** {pct(r.get('cap_rate'))}")
            st.write(f"- **Cash-on-cash:** {pct(r.get('coc'))}")
            st.write(f"- **DSCR:** {r.get('dscr'):.2f}" if isinstance(r.get("dscr"), (int,float)) else "- **DSCR:** —")
            st.write(f"- **IRR (est.):** {pct(r.get('irr'))}")

            if r.get("price_change_pct") is not None:
                st.write(f"- **Since last sale:** {pct(r.get('price_change_pct'))}")

            if r.get("flags"):
                st.markdown("#### Flags")
                for f in r["flags"].split(";"):
                    if f.strip():
                        st.write(f"- {f.strip()}")

            st.markdown("#### Data sources used")
            st.write(r.get("sources","Manual / none"))

            if r.get("memo"):
                st.markdown("#### AI investment memo")
                st.write(r["memo"])

            st.success(f"Saved report #{r['report_id']}. (See Reports tab)")

            with st.expander("Audit trail (debug)", expanded=False):
                st.json(r["payload"])
        else:
            st.caption("Run Link→Grade to see output here.")
        st.markdown("</div>", unsafe_allow_html=True)