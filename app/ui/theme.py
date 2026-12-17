"""
Presentation theme for the Nablus healthcare app (map-first shell, RTL, IBM Plex Sans Arabic).

CSS only: no backend, GIS, MCP or LLM logic lives here.
Import in streamlit_app.py:  from ui.theme import CSS  ->  st.markdown(CSS, unsafe_allow_html=True)
"""

CSS = """
<style>
@font-face { font-family: "IBM Plex Sans Arabic"; src: url("app/static/fonts/IBMPlexSansArabic-Regular.woff2") format("woff2"); font-weight: 400; font-style: normal; font-display: swap; }
@font-face { font-family: "IBM Plex Sans Arabic"; src: url("app/static/fonts/IBMPlexSansArabic-Medium.woff2") format("woff2"); font-weight: 500; font-style: normal; font-display: swap; }
@font-face { font-family: "IBM Plex Sans Arabic"; src: url("app/static/fonts/IBMPlexSansArabic-SemiBold.woff2") format("woff2"); font-weight: 600; font-style: normal; font-display: swap; }
@font-face { font-family: "IBM Plex Sans Arabic"; src: url("app/static/fonts/IBMPlexSansArabic-Bold.woff2") format("woff2"); font-weight: 700; font-style: normal; font-display: swap; }

:root {
  --teal: #0f8a70; --teal-700: #0a6b57; --teal-50: #eef8f5; --teal-100: #d9f0e8;
  --ink: #13211f; --muted: #64766f; --line: #e4ece9; --soft: #f6faf9;
  --red: #d1495b; --blue: #257de0; --orange: #e8772e;
}
html, body, .stApp, .stApp button, .stApp input, .stApp textarea, .stApp select {
  font-family: "IBM Plex Sans Arabic", "Segoe UI", Tahoma, Arial, sans-serif !important;
}
.stApp { height: 100vh; overflow: hidden; background: #fff; color: var(--ink); }
header[data-testid="stHeader"] { display: none !important; }
[data-testid="stToolbar"], [data-testid="stDecoration"] { display: none !important; }
[data-testid="stMain"] { height: 100vh; overflow: hidden; }
[data-testid="stMainBlockContainer"] {
  padding: 0 !important; max-width: 100% !important; height: 100vh !important;
  display: flex; flex-direction: column; overflow: hidden;
}
[data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] {
  display: flex; flex-direction: column; height: 100vh; min-height: 0; gap: 0 !important;
}
[data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] > [data-testid="stLayoutWrapper"] {
  display: flex; min-height: 0; flex: 0 0 auto;
}
[data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] > [data-testid="stLayoutWrapper"]:has(.st-key-topbar) {
  flex: 0 0 56px;
}
[data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] > [data-testid="stLayoutWrapper"]:has([class*="st-key-ws-"]) {
  flex: 1 1 auto; min-height: 0; overflow: hidden;
}
[data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] > [data-testid="stLayoutWrapper"]:has(.st-key-mobile-switch) {
  display: none;
}

/* ---- RTL text for widgets and markdown ---- */
[data-testid="stMarkdownContainer"], [data-testid="stChatMessageContent"], [data-testid="stCaptionContainer"],
[data-testid="stWidgetLabel"], [data-testid="stHeading"], h1, h2, h3, label, textarea, input, [data-testid="stAlert"],
[data-testid="stExpander"] summary, [data-testid="stStatusWidget"], [data-testid="stRadio"], [data-testid="stCheckbox"],
[data-testid="stSelectbox"], .stButton button, [data-testid="stNumberInput"], [data-testid="stTextInput"],
[data-testid="stPopoverBody"], [data-testid="stMultiSelect"] { direction: rtl; text-align: right; }
code, pre, .leaflet-container { direction: ltr; text-align: left; }
[data-testid="stDataFrame"] { direction: rtl; }
[data-testid="stPopoverBody"] { width: 350px !important; max-width: min(350px, 94vw) !important; min-width: 0 !important; }
[data-testid="stPopoverBody"] [data-testid="stVerticalBlock"] { gap: 0.45rem; }

/* ---- top bar ---- */
.st-key-topbar { flex: 0 0 56px; height: 56px; padding: 0 16px; border-bottom: 1px solid var(--line);
  background: #fff; z-index: 20; display: flex; align-items: center; }
.st-key-topbar > div { width: 100%; }
.st-key-topbar [data-testid="stVerticalBlock"] { gap: 0 !important; }
.st-key-topbar [data-testid="stHorizontalBlock"] { align-items: center; gap: 14px; flex-wrap: nowrap !important;
  flex-direction: row !important; width: 100%; }
.st-key-topbar [data-testid="stColumn"] { justify-content: center; padding: 0; width: auto !important;
  min-width: 0 !important; }
.brand { display: flex; align-items: center; gap: 10px; direction: rtl; justify-content: flex-start; }
.brand .logo { width: 34px; height: 34px; border-radius: 10px; background: var(--teal); display: grid; place-items: center;
  color: #fff; box-shadow: 0 2px 6px rgba(15, 138, 112, .25); flex: none; }
.brand .logo svg { width: 19px; height: 19px; }
.brand b { display: block; font-size: 15px; font-weight: 700; line-height: 1.15; color: var(--ink); white-space: nowrap; }
.brand span { display: block; font-size: 10.5px; color: var(--muted); line-height: 1.4; white-space: nowrap; }
.st-key-searchbox { max-width: 460px; margin: 0 auto; }
.st-key-searchbox [data-testid="stForm"] { border: 1px solid var(--line); border-radius: 999px; background: var(--soft);
  padding: 1px 6px 1px 2px; margin: 0; }
.st-key-searchbox [data-testid="stForm"] [data-testid="stHorizontalBlock"] { gap: 2px; align-items: center; }
.st-key-searchbox [data-testid="stTextInput"] { margin: 0; }
.st-key-searchbox [data-baseweb="input"] { border: none !important; background: transparent !important; min-height: 32px; }
.st-key-searchbox input { height: 32px; padding: 0 8px; font-size: 12.5px; }
.st-key-searchbox [data-testid="stFormSubmitButton"] { margin: 0; }
.st-key-searchbox [data-testid="stFormSubmitButton"] button { width: 30px; height: 30px; min-height: 30px; border-radius: 50%;
  border: 0; background: transparent; color: #6e807b; padding: 0; }
.st-key-topbar [data-testid="stPopover"] { width: 100%; }
.st-key-topbar [data-testid="stPopover"] button { width: 100%; height: 34px; min-height: 34px; border-radius: 999px;
  border: 1px solid var(--line); background: #fff; font-size: 12.5px; font-weight: 500; color: #243a36; padding: 0 10px; }
.st-key-topbar [data-testid="stPopover"] button p { font-size: 12.5px; font-weight: 500; }
.st-key-topbar [data-testid="stPopover"] button svg,
.st-key-topbar [data-testid="stPopover"] button [data-testid="stIconMaterial"],
.st-key-topbar [data-testid="stPopover"] button div[aria-hidden="true"],
.st-key-topbar [data-testid="stPopover"] button > div:not(:first-child) { display: none !important; }
.st-key-topbar .stButton button { height: 34px; min-height: 34px; border-radius: 999px; }
.st-key-geobtn iframe { height: 34px !important; width: 90px !important; display: block; }
.st-key-geobtn [data-testid="stCustomComponentV1"] { width: 90px; }
.status-dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; background: #18a37f;
  box-shadow: 0 0 0 3px #d9f2ea; margin: 0 4px; }

/* ---- mobile map/chat switch (hidden on desktop) ---- */
.st-key-mobile-switch { display: none !important; }

/* ---- workspace: map (flex) + chat panel (fixed 392px) ---- */
.st-key-workspace, [class*="st-key-ws-"] {
  flex: 1 1 auto; min-height: 0 !important; height: auto !important; overflow: hidden;
}
[class*="st-key-ws-"] > div { height: 100%; min-height: 0; }
[class*="st-key-ws-"] > div > [data-testid="stVerticalBlock"] { gap: 0 !important; height: 100%; min-height: 0; }
[class*="st-key-ws-"] [data-testid="stHorizontalBlock"] { height: 100%; gap: 0 !important; flex-wrap: nowrap !important;
  align-items: stretch; min-height: 0; }
[class*="st-key-ws-"] [data-testid="stColumn"] { height: 100%; min-height: 0; padding: 0 !important; }
[class*="st-key-ws-"] [data-testid="stColumn"] > [data-testid="stVerticalBlock"] {
  flex: 1 1 auto; height: 100%; min-height: 0; display: flex; flex-direction: column; }
[class*="st-key-ws-"] [data-testid="stColumn"] > [data-testid="stVerticalBlock"] > [data-testid="stLayoutWrapper"] {
  flex: 1 1 auto; min-height: 0; display: flex; flex-direction: column; }
[class*="st-key-ws-"] [data-testid="stColumn"] > [data-testid="stVerticalBlock"] > [data-testid="stLayoutWrapper"] > * {
  flex: 1 1 auto; min-height: 0; }
[class*="st-key-ws-"] [data-testid="stColumn"]:has(.st-key-mapcol) { flex: 1 1 0 !important; width: auto !important;
  max-width: none !important; min-width: 0 !important; }
[class*="st-key-ws-"] [data-testid="stColumn"]:has(.st-key-chatcol) { flex: 0 0 392px !important; width: 392px !important;
  max-width: 392px !important; border-left: 1px solid var(--line); background: #fff; }
.st-key-mapcol { height: 100% !important; width: 100%; min-height: 0; overflow: hidden; display: flex;
  flex-direction: column; }
.st-key-mapcol > div { height: 100%; min-height: 0; flex: 1 1 auto; display: flex; flex-direction: column; }
.st-key-mapcol > div > div { flex: 1 1 auto; min-height: 0; }
.st-key-mapcol [data-testid="stElementContainer"] { height: 100%; }
.st-key-mapcol [data-testid="stCustomComponentV1"] { height: 100% !important; }
.st-key-mapcol iframe { height: 100% !important; width: 100% !important; display: block; border: 0; }

/* ---- chat panel ---- */
.st-key-chatcol { height: 100% !important; min-height: 0; display: flex; flex-direction: column; }
.st-key-chatcol > div { display: flex; flex-direction: column; min-height: 0; gap: 0 !important; flex: 0 0 auto; }
.st-key-chatcol > div:has(> .st-key-msgs) { flex: 1 1 auto; min-height: 0; overflow: hidden; }
.st-key-chatcol > div:has(> .st-key-msgs) > .st-key-msgs { flex: 1 1 auto; height: auto !important; min-height: 0; }
.st-key-chathead { flex: 0 0 auto; border-bottom: 1px solid var(--line); padding: 8px 12px; background: #fff; }
.st-key-chathead [data-testid="stHorizontalBlock"] { gap: 5px; align-items: center; flex-wrap: nowrap !important;
  flex-direction: row !important; }
.st-key-chathead [data-testid="stColumn"] { padding: 0; justify-content: center; flex: 0 0 auto !important;
  width: auto !important; min-width: 0 !important; }
.st-key-chathead [data-testid="stColumn"]:has(.chat-title) { flex: 1 1 auto !important; }
.chat-title { display: flex; align-items: center; gap: 8px; direction: rtl; }
.ai-avatar { width: 28px; height: 28px; border-radius: 9px; background: linear-gradient(135deg, #0f8a70, #14a88a);
  display: grid; place-items: center; color: #fff; flex: none; }
.ai-avatar svg { width: 15px; height: 15px; }
.chat-title b { display: block; font-size: 13.5px; font-weight: 600; line-height: 1.2; white-space: nowrap; }
.chat-title span { display: flex; align-items: center; gap: 4px; font-size: 10px; color: var(--muted); white-space: nowrap; }
.chat-title span i { width: 6px; height: 6px; border-radius: 50%; background: #18a37f; display: inline-block; }
.st-key-chathead [data-testid="stPopover"] button, .st-key-chathead .stButton button {
  height: 30px; min-height: 30px; width: 30px; border-radius: 8px; padding: 0; font-size: 11px; white-space: nowrap; }
.st-key-chathead [data-testid="stPopover"] button svg,
.st-key-chathead [data-testid="stPopover"] button [data-testid="stIconMaterial"],
.st-key-chathead [data-testid="stPopover"] button div[aria-hidden="true"],
.st-key-chathead [data-testid="stPopover"] button > div:not(:first-child) { display: none !important; }
.st-key-chathead [data-testid="stPopover"] button p { margin: 0; }
.st-key-chathead [data-testid="stPopover"] button p { font-size: 11px; }
.st-key-notice { flex: 0 0 auto; }
.st-key-notice:empty { display: none; }
.st-key-notice [data-testid="stAlert"] { padding: 6px 10px; font-size: 12px; margin: 6px 10px 0; }
.st-key-notice:has(:not(:empty)) { padding-top: 0; }
.st-key-msgs { flex: 1 1 auto !important; min-height: 0 !important; overflow-y: auto !important; padding: 10px 12px 6px;
  height: auto !important; scrollbar-width: thin; }
.st-key-msgs > div { gap: 0.45rem !important; }
.st-key-msgs [data-testid="stStatusWidget"] { margin-bottom: 4px; }
.chat-empty { display: flex; flex-direction: column; align-items: center; text-align: center; gap: 8px; padding: 30px 16px 14px;
  direction: rtl; }
.chat-empty .ai-avatar { width: 46px; height: 46px; border-radius: 14px; }
.chat-empty .ai-avatar svg { width: 24px; height: 24px; }
.chat-empty b { font-size: 16px; font-weight: 700; color: #0d2d27; line-height: 1.3; }
.chat-empty p { margin: 0; font-size: 12.5px; color: var(--muted); line-height: 1.75; max-width: 280px; }
.st-key-chatinput { flex: 0 0 auto; border-top: 1px solid var(--line); padding: 8px 12px 10px; background: #fff; }
.st-key-chatinput > div { gap: 0 !important; }
.st-key-chatinput [data-testid="stChatInput"] { background: transparent; padding: 0; }
.st-key-chatinput [data-testid="stChatInput"] > div { border: 1px solid #d9e6e2; border-radius: 16px; background: #fff;
  box-shadow: 0 1px 3px rgba(16, 50, 45, .05); padding: 2px 4px; }
.st-key-chatinput [data-testid="stChatInput"] > div > div { padding: 0 !important; min-height: 0 !important; height: auto !important; }
.st-key-chatinput [data-baseweb="textarea"] { min-height: 0 !important; height: 36px !important; }
.st-key-chatinput [data-testid="stChatInputTextArea"] { font-size: 12.5px; height: 36px !important; min-height: 36px !important;
  max-height: 36px !important; padding: 5px 8px !important; }
.st-key-chatinput [data-testid="stChatInputSubmitButton"] { border-radius: 50%; background: var(--teal) !important;
  color: #fff !important; width: 32px; height: 32px; min-height: 32px; }
.st-key-chatinput [data-testid="stChatInputSubmitButton"] svg { fill: #fff; }

/* ---- chat messages ---- */
.st-key-msgs [data-testid="stChatMessage"] { background: transparent; padding: 0 0 6px; gap: 8px;
  border-radius: 12px; }
.st-key-msgs [data-testid="stChatMessage"] [data-testid="stChatMessageAvatarUser"],
.st-key-msgs [data-testid="stChatMessage"] [data-testid="stChatMessageAvatarAssistant"] { display: none; }
.st-key-msgs [data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) [data-testid="stChatMessageContent"] {
  background: var(--teal-50); border: 1px solid #d8ece5; color: #173c35; font-size: 12.5px; line-height: 1.65;
  padding: 8px 12px; border-radius: 14px 14px 14px 4px; max-width: 92%; }
.st-key-msgs [data-testid="stChatMessageContent"] { font-size: 13px; line-height: 1.75; }
.st-key-msgs [data-testid="stExpander"] { border: 1px solid var(--line); border-radius: 10px; margin: 4px 0; }

/* ---- shared bits (popovers, cards, chat extras) ---- */
.kpi { background: var(--soft); border: 1px solid var(--line); border-radius: 10px; padding: 8px 11px; direction: rtl;
       text-align: right; margin-bottom: 2px; }
.kpi .v { font-size: 1.15rem; font-weight: 700; color: #0b3b33; line-height: 1.3; }
.kpi .l { font-size: 0.74rem; color: var(--ink); }
.kpi .s { font-size: 0.66rem; color: var(--muted); margin-top: 1px; }
.chips { display: inline-flex; flex-wrap: wrap; gap: 6px; margin: 0 0 0.1rem 0; }
.chip { display: inline-flex; align-items: center; gap: 5px; padding: 3px 12px; border-radius: 999px; font-size: 0.72rem;
        background: #fff; border: 1px solid var(--line); color: var(--ink); white-space: normal; max-width: 100%; overflow-wrap: anywhere; }
.chip.ok { background: #e7f5f0; border-color: #b7dfd3; color: #0a5c4b; }
.chip.off { background: #fff6e6; border-color: #f0d7a8; color: #7a5200; }
.chip.err { background: #fdecee; border-color: #f3c2c7; color: #8f1d2c; }
.dot { width: 7px; height: 7px; border-radius: 50%; background: currentColor; display: inline-block; }
.origin-box { background: #e9f5f1; border: 1px solid #a9d8ca; border-radius: 8px; padding: 6px 8px; margin: 4px 0; font-size: 13px; }
.badge { display: inline-block; padding: 1px 8px; border-radius: 9px; font-size: 0.75rem; margin-inline-start: 6px; }
.ok { background: #e3f6ee; color: #0b6b47; } .warn { background: #fff3dc; color: #8a5a00; } .err { background: #fde7e9; color: #9b1c2c; }
.note { font-size: 0.78rem; color: #5b6b7c; direction: rtl; text-align: right; }
.settings { font-size: 0.8rem; color: #145e51; background: #eef7f4; border-radius: 6px; padding: 3px 8px; margin: 4px 0; direction: rtl; }
.stApp .stButton button { border-radius: 9px; }
.stApp [data-testid="stPopoverBody"] { direction: rtl; }
.stApp [data-testid="stPopoverBody"] p, .stApp [data-testid="stPopoverBody"] label { white-space: normal; overflow-wrap: anywhere; }
.stApp [data-testid="stPopoverBody"] [data-testid="stRadioOption"] { white-space: normal !important; max-width: 100%; align-items: flex-start; }
.stApp [data-testid="stPopoverBody"] [data-testid="stRadioOption"] p { white-space: normal !important; line-height: 1.4; overflow-wrap: anywhere; }
.stApp [data-testid="stPopoverBody"] [data-testid="stExpander"] summary { height: auto; min-height: 2rem; }
.st-key-direct_box [data-testid="stVerticalBlock"] { gap: 0.5rem; }

/* ---- mobile: one view at a time (map | chat) ---- */
@media (max-width: 760px) {
  [data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] > [data-testid="stLayoutWrapper"]:has(.st-key-topbar) {
    flex: 0 0 auto; }
  [data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] > [data-testid="stLayoutWrapper"]:has(.st-key-mobile-switch) {
    display: flex; flex: 0 0 auto; }
  .st-key-mobile-switch { display: block !important; border-bottom: 1px solid var(--line);
    padding: 4px 10px 6px; background: #fff; }
  [class*="st-key-ws-map"] .st-key-chatcol,
  [class*="st-key-ws-map"] [data-testid="stColumn"]:has(.st-key-chatcol) { display: none !important; }
  [class*="st-key-ws-chat"] .st-key-mapcol,
  [class*="st-key-ws-chat"] [data-testid="stColumn"]:has(.st-key-mapcol) { display: none !important; }
  [class*="st-key-ws-"] [data-testid="stColumn"]:has(.st-key-chatcol),
  [class*="st-key-ws-"] [data-testid="stColumn"]:has(.st-key-mapcol) {
    flex: 1 1 100% !important; width: 100% !important; max-width: 100% !important; border-left: 0 !important; }
  .st-key-ws-chat .st-key-mapcol,
  .st-key-ws-chat [data-testid="stColumn"]:has(.st-key-mapcol),
  .st-key-ws-map .st-key-chatcol,
  .st-key-ws-map [data-testid="stColumn"]:has(.st-key-chatcol) { display: none !important; }
  .st-key-topbar { flex: 0 0 auto; height: auto; padding: 6px 8px; }
  .st-key-topbar > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] { flex-wrap: wrap !important; gap: 5px 6px; }
  .st-key-topbar > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
    flex: 0 0 auto !important; width: auto !important; max-width: none !important; }
  .st-key-topbar [data-testid="stHorizontalBlock"] [data-testid="stColumn"] {
    flex: 0 0 auto !important; width: auto !important; max-width: none !important; }
  .st-key-topbar > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:has(.st-key-geobtn) {
    order: 1; flex: 0 0 auto !important; }
  .st-key-topbar > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:has(.brand) {
    order: 2; flex: 1 1 auto !important; justify-content: flex-end; }
  .st-key-topbar > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:has(.st-key-searchbox) {
    order: 3; flex: 1 1 100% !important; width: 100% !important; max-width: 100% !important; }
  .st-key-topbar > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:has(.brand) ~ [data-testid="stColumn"]:has(.st-key-geobtn) ~ * { }
  .st-key-topbar .status-dot { display: none; }
  .st-key-topbar [data-testid="stColumn"] { gap: 0; }
  .st-key-topbar [data-testid="stHorizontalBlock"] [data-testid="stHorizontalBlock"] { gap: 4px; flex-wrap: nowrap !important; }
  .st-key-geobtn iframe { width: 82px !important; }
  .st-key-geobtn [data-testid="stCustomComponentV1"] { width: 82px; }
  .st-key-topbar [data-testid="stPopover"] button, .st-key-topbar .stButton button { height: 32px; min-height: 32px; padding: 0 8px; font-size: 11.5px; }
  .st-key-topbar [data-testid="stPopover"] button p { font-size: 11.5px; }
  .brand { gap: 7px; }
  .brand .logo { width: 30px; height: 30px; border-radius: 9px; }
  .brand b { font-size: 13px; }
  .brand span { display: none; }
  .st-key-searchbox { max-width: none; }
  .st-key-chathead { padding: 6px 10px; }
  .st-key-msgs { padding: 8px 10px 4px; }
  .st-key-chatinput { padding: 6px 10px 8px; }
  .st-key-topbar [data-testid="stPopoverBody"] { width: min(350px, 92vw) !important; max-width: min(350px, 92vw) !important; }
  .st-key-ws-chat .st-key-chatcol,
  .st-key-ws-chat [data-testid="stColumn"]:has(.st-key-chatcol) { display: flex !important; }
  .st-key-ws-map .st-key-chatcol,
  .st-key-ws-map [data-testid="stColumn"]:has(.st-key-chatcol) { display: none !important; }
}
@media (max-width: 640px) {
  .kpi .v { font-size: 1.05rem; } .kpi .l { font-size: 0.72rem; } .kpi .s { font-size: 0.64rem; }
  .kpi { padding: 6px 9px; }
}

/* ---- "clear results" button over the map (under the map controls) ---- */
.st-key-mapcol, .st-key-mapcol > div { position: relative; }
.st-key-mapcol [data-testid="stElementContainer"].st-key-map_clear, .st-key-map_clear { position: absolute !important; top: 54px; left: 54px;
  z-index: 10; height: auto !important; width: auto !important; flex: none !important; }
.st-key-map_clear button { background: #fff; border: 1px solid #c9d6d2; border-radius: 999px; color: #b3263a; height: 32px; min-height: 32px;
  padding: 0 12px; box-shadow: 0 1px 4px #0003; white-space: nowrap; }
.st-key-map_clear button p { font-size: 12px; font-weight: 600; }
/* ---- quick-question chips: full text, never cut ---- */
.st-key-chatinput .stButton button { padding: 4px 4px; height: auto; min-height: 36px; }
.st-key-chatinput .stButton button p { font-size: 11.5px !important; white-space: normal !important; overflow: visible !important; line-height: 1.3; }

/* ---- numbered lists in answers: keep the numbers inside the panel (RTL) ---- */
.st-key-msgs [data-testid="stMarkdownContainer"] ol, .st-key-msgs [data-testid="stMarkdownContainer"] ul {
  padding: 0 24px 0 0 !important; margin-right: 0 !important; margin-left: 0 !important; }
.st-key-msgs [data-testid="stMarkdownContainer"] li { margin-right: 0 !important; padding-right: 2px !important; }
/* ---- facility result cards ---- */
.facility-card { background: #fff; border: 1px solid var(--line); border-radius: 12px; padding: 8px 10px; margin: 6px 0;
  direction: rtl; text-align: right; box-shadow: 0 1px 3px rgba(16,50,45,.04); }
.facility-card .fc-head { display: flex; align-items: center; gap: 6px; margin-bottom: 2px; }
.facility-card .fc-rank { background: var(--teal-50); color: var(--teal-700); border-radius: 6px; padding: 1px 6px;
  font-size: 11px; font-weight: 700; }
.facility-card .fc-name { font-size: 13px; font-weight: 600; color: var(--ink); flex: 1; }
.facility-card .fc-new { font-size: 11px; }
.facility-card .fc-cat { font-size: 11px; color: var(--muted); margin-bottom: 4px; }
.facility-card .fc-metrics { display: flex; gap: 10px; font-size: 11.5px; color: #243a36; }
.facility-card .fc-metrics span { background: var(--soft); border-radius: 6px; padding: 1px 6px; }
</style>
"""
