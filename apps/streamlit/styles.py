NEWSROOM_CSS = """
<style>
:root {
  --paper: #f4f0e7;
  --ink: #17211c;
  --muted: #657069;
  --rule: #c9c1b3;
  --civic-blue: #174d67;
  --signal: #b44b2c;
  --wash: #e6ece8;
}

.stApp {
  background:
    linear-gradient(rgba(23, 33, 28, 0.025) 1px, transparent 1px),
    var(--paper);
  background-size: 100% 28px;
  color: var(--ink);
}

[data-testid="stMainBlockContainer"] {
  max-width: 1120px;
  padding-top: 2.25rem;
  padding-bottom: 5rem;
}

h1, h2, h3 {
  color: var(--ink) !important;
  font-family: Georgia, "Times New Roman", serif !important;
  letter-spacing: -0.025em;
}

h1 {
  font-size: clamp(2.65rem, 7vw, 5.4rem) !important;
  line-height: 0.95 !important;
  max-width: 930px;
}

h2 {
  border-top: 2px solid var(--ink);
  font-size: clamp(1.8rem, 4vw, 2.6rem) !important;
  margin-top: 2.4rem !important;
  padding-top: 0.55rem !important;
}

h3 { font-size: 1.45rem !important; }

p, label, [data-testid="stCaptionContainer"] {
  font-family: "IBM Plex Sans", "Helvetica Neue", Arial, sans-serif;
}

[data-testid="stCaptionContainer"] p {
  color: var(--muted);
  letter-spacing: 0.025em;
}

[data-testid="stAlert"] {
  background: var(--wash);
  border: 0;
  border-left: 5px solid var(--civic-blue);
  border-radius: 0;
}

[data-testid="stVerticalBlockBorderWrapper"] {
  background: rgba(255, 253, 248, 0.62);
  border: 1px solid var(--rule) !important;
  border-radius: 0 !important;
  box-shadow: 5px 5px 0 rgba(23, 33, 28, 0.06);
}

[data-testid="stMetric"] {
  border-left: 2px solid var(--signal);
  padding-left: 0.75rem;
}

[data-testid="stMetricValue"] {
  color: var(--ink);
  font-family: Georgia, "Times New Roman", serif;
}

.stButton > button, .stLinkButton > a {
  background: var(--ink) !important;
  border: 1px solid var(--ink) !important;
  border-radius: 0 !important;
  color: #fffdf8 !important;
  font-weight: 700 !important;
  letter-spacing: 0.015em;
}

.stButton > button:hover, .stLinkButton > a:hover {
  background: var(--signal) !important;
  border-color: var(--signal) !important;
}

[data-testid="stProgressBar"] > div > div {
  background-color: var(--signal) !important;
}

[data-testid="stTextInputRootElement"],
[data-baseweb="input"] {
  background: #fffdf8;
  border-radius: 0 !important;
}

hr { border-color: var(--rule) !important; }

@media (max-width: 700px) {
  [data-testid="stMainBlockContainer"] {
    padding-left: 1rem;
    padding-right: 1rem;
    padding-top: 1rem;
  }

  h1 { font-size: 2.8rem !important; }

  [data-testid="column"] {
    min-width: 100% !important;
    width: 100% !important;
  }

  .stLinkButton > a, .stButton > button { width: 100%; }
}
</style>
"""
