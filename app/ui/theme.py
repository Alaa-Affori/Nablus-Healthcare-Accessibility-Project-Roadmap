"""
Presentation theme for the Nablus healthcare app (Phase 1: visual identity, compact layout, RTL).

CSS only: no backend, GIS, MCP or LLM logic lives here.
Import in streamlit_app.py:  from ui.theme import CSS  ->  st.markdown(CSS, unsafe_allow_html=True)
"""

CSS = """
<style>
:root {
  --nab-teal: #0e8a72;
  --nab-teal-dark: #0a6b58;
  --nab-ink: #142624;
  --nab-muted: #566a67;
  --nab-line: #dce8e4;
  --nab-bg: #f3f8f6;
}
html, body { font-family: "Segoe UI", Tahoma, "Noto Naskh Arabic", Arial, sans-serif; color: var(--nab-ink); }
[data-testid="stMarkdownContainer"], [data-testid="stChatMessageContent"], [data-testid="stCaptionContainer"],
[data-testid="stWidgetLabel"], [data-testid="stHeading"], h1, h2, h3, label, textarea, input, [data-testid="stAlert"],
[data-testid="stExpander"] summary, [data-testid="stStatusWidget"], [data-testid="stRadio"], [data-testid="stCheckbox"],
[data-testid="stSelectbox"], .stButton button, [data-testid="stNumberInput"], [data-testid="stTextInput"] {
  direction: rtl; text-align: right; }
code, pre, .leaflet-container { direction: ltr; text-align: left; }
[data-testid="stDataFrame"] { direction: rtl; }

/* ---- compact page frame (more room for map + chat) ---- */
header[data-testid="stHeader"] { background: transparent; height: 2.1rem; }
[data-testid="stToolbar"] { display: none; }
.block-container { padding: 0.45rem 1.1rem 1.1rem !important; max-width: 1760px; }
[data-testid="stMain"] [data-testid="stVerticalBlock"] { gap: 0.55rem; }

/* ---- compact header with status chips ---- */
.app-head h1 { font-size: 1.42rem !important; font-weight: 700; color: var(--nab-ink); margin: 0 0 0.1rem 0; padding: 0; line-height: 1.35; }
.app-head .app-sub { font-size: 0.8rem; color: var(--nab-muted); margin: 0 0 0.3rem 0; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; margin: 0 0 0.1rem 0; }
.chip { display: inline-flex; align-items: center; gap: 5px; padding: 2px 10px; border-radius: 999px; font-size: 0.75rem;
        background: #fff; border: 1px solid var(--nab-line); color: var(--nab-ink); white-space: normal; }
.chip.ok { background: #e7f5f0; border-color: #b7dfd3; color: #0a5c4b; }
.chip.off { background: #fff6e6; border-color: #f0d7a8; color: #7a5200; }
.chip.err { background: #fdecee; border-color: #f3c2c7; color: #8f1d2c; }
.dot { width: 7px; height: 7px; border-radius: 50%; background: currentColor; display: inline-block; }

/* ---- compact KPI strip ---- */
.kpi { background: #f7fbfa; border: 1px solid var(--nab-line); border-radius: 8px; padding: 7px 12px; direction: rtl;
       text-align: right; margin-bottom: 2px; }
.kpi .v { font-size: 1.2rem; font-weight: 700; color: #0b3b33; line-height: 1.3; }
.kpi .l { font-size: 0.76rem; color: var(--nab-ink); }
.kpi .s { font-size: 0.67rem; color: var(--nab-muted); margin-top: 1px; }

/* ---- sidebar: readable, wrapped, mixed Arabic/English ---- */
[data-testid="stSidebar"] { width: 335px !important; min-width: 335px !important; max-width: 335px !important; }
[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] { padding: 0.7rem 0.8rem 1.2rem; }
[data-testid="stSidebar"] [data-testid="stVerticalBlock"] { gap: 0.4rem; }
[data-testid="stSidebar"] p, [data-testid="stSidebar"] label, [data-testid="stSidebar"] [data-testid="stMarkdownContainer"] {
  white-space: normal !important; overflow-wrap: anywhere; }
[data-testid="stSidebar"] [data-testid="stRadioOption"] { white-space: normal !important; max-width: 100%; align-items: flex-start; }
[data-testid="stSidebar"] [data-testid="stRadioOption"] p { white-space: normal !important; line-height: 1.4; overflow-wrap: anywhere; }
[data-testid="stSidebar"] [data-testid="stRadioOption"] > div:last-child { min-width: 0; flex: 1 1 auto; }
[data-testid="stSidebar"] [data-testid="stExpander"] summary { height: auto; min-height: 2rem; padding-top: 0.35rem; padding-bottom: 0.35rem; }
[data-testid="stSidebar"] [data-testid="stExpander"] summary p { white-space: normal !important; overflow-wrap: anywhere; }
[data-testid="stSidebar"] .stButton button { white-space: normal !important; height: auto; min-height: 2.1rem; padding-top: 0.3rem; padding-bottom: 0.3rem; line-height: 1.35; }
[data-testid="stSidebar"] code { direction: ltr; unicode-bidi: isolate; display: inline-block; white-space: normal;
  word-break: break-word; font-size: 0.72rem; }
[data-testid="stSidebar"] h2, [data-testid="stSidebar"] [data-testid="stHeading"] { font-size: 1.05rem; }
.origin-box { background: #e9f5f1; border: 1px solid #a9d8ca; border-radius: 6px; padding: 6px 8px; margin: 4px 0; font-size: 14px; }
@media (max-width: 700px) {
  [data-testid="stSidebar"] { width: min(88vw, 335px) !important; min-width: min(88vw, 335px) !important; max-width: 88vw !important; }
}

/* ---- chat + results text ---- */
[data-testid="stChatMessage"] { flex-direction: row-reverse; }
.badge { display: inline-block; padding: 1px 8px; border-radius: 9px; font-size: 0.75rem; margin-inline-start: 6px; }
.ok { background: #e3f6ee; color: #0b6b47; } .warn { background: #fff3dc; color: #8a5a00; } .err { background: #fde7e9; color: #9b1c2c; }
.note { font-size: 0.78rem; color: #5b6b7c; direction: rtl; text-align: right; }
.settings { font-size: 0.82rem; color: #145e51; background: #eef7f4; border-radius: 6px; padding: 3px 8px; margin: 4px 0; direction: rtl; }

/* ---- responsive base ---- */
@media (max-width: 1100px) {
  .block-container { padding: 0.4rem 0.8rem 1rem !important; }
  .app-head h1 { font-size: 1.22rem !important; }
}
@media (max-width: 640px) {
  .kpi .v { font-size: 1.05rem; } .kpi .l { font-size: 0.72rem; } .kpi .s { font-size: 0.64rem; }
  .kpi { padding: 6px 9px; }
  .app-head h1 { font-size: 1.08rem !important; } .app-head .app-sub { font-size: 0.74rem; }
  .chip { font-size: 0.7rem; }
}
</style>
"""
