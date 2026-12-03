"""Reel Tracker dashboard entry point (`reeltracker serve` runs this with Streamlit)."""
import sys
from pathlib import Path

import streamlit as st

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

st.set_page_config(page_title="Reel Tracker: Comp Reels", page_icon="🎬", layout="wide")

pages = [
    st.Page(str(HERE / "pages" / "this_week.py"), title="This Week", icon="🏠", url_path="this_week", default=True),
    st.Page(str(HERE / "pages" / "reel_gallery.py"), title="Reel Gallery", icon="🎞️", url_path="reel_gallery"),
    st.Page(str(HERE / "pages" / "whats_working.py"), title="What's Working", icon="📈", url_path="whats_working"),
    st.Page(str(HERE / "pages" / "property_profiles.py"), title="Property Profiles", icon="🏢",
            url_path="property_profiles"),
    st.Page(str(HERE / "pages" / "digests.py"), title="Digests", icon="📝", url_path="digests"),
    st.Page(str(HERE / "pages" / "data_export.py"), title="Data & Export", icon="📦", url_path="data_export"),
]
st.navigation(pages).run()
