HIGH_CONTRAST_CSS = """
<style>
:root{
  --bg:#f6f8fb; --panel:#ffffff; --text:#111827; --muted:#4b5563;
  --border:#e5e7eb; --shadow:rgba(17,24,39,.08);
  --accent:#2563eb; --accent2:#7c3aed;
}
html,body,[data-testid="stAppViewContainer"]{background:var(--bg)!important;color:var(--text)!important;}
*{font-family:ui-sans-serif,system-ui,-apple-system,Segoe UI,Roboto,Helvetica,Arial,"Apple Color Emoji","Segoe UI Emoji";}
section[data-testid="stSidebar"]{background:var(--panel)!important;border-right:1px solid var(--border)!important;}
.card{background:var(--panel);border:1px solid var(--border);border-radius:16px;padding:14px;box-shadow:0 12px 30px var(--shadow);}
.header{display:flex;justify-content:space-between;align-items:center;gap:12px;padding:14px 16px;border-radius:14px;
background:linear-gradient(90deg,var(--accent),var(--accent2));box-shadow:0 10px 30px var(--shadow);margin:8px 0 14px 0;}
.header .title{color:#fff;font-weight:800;font-size:22px;margin:0;}
.header .subtitle{color:rgba(255,255,255,.86);font-size:13px;margin:2px 0 0 0;}
.pill{display:inline-block;padding:6px 10px;border-radius:999px;background:rgba(255,255,255,.18);
border:1px solid rgba(255,255,255,.26);color:#fff;font-weight:700;font-size:12px;}
</style>
"""
