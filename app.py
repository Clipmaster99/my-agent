import hashlib
import importlib
import streamlit as st
import agent
import demo
import review_log

importlib.reload(demo)
importlib.reload(agent)
importlib.reload(review_log)

from agent import run_agent
from demo import SECTIONS
from review_log import append_review_entry, load_review_log

st.set_page_config(
    page_title="Adult Forum Story Rule Breakage Agent",
    page_icon="🛡️",
    layout="wide"
)

# Read API credentials & optional GitHub log token from Streamlit secrets
api_key = st.secrets.get("AI_API_KEY", "demo-mode")
base_url = st.secrets.get("AI_BASE_URL", "")
model_name = st.secrets.get("AI_MODEL", "")
github_token = st.secrets.get("GITHUB_TOKEN", "")

# Check URL query param (?view=log) so the new link opens the table directly
current_view = st.query_params.get("view", "review")

nav_col1, nav_col2, _ = st.columns([1.4, 1.8, 5])
with nav_col1:
    if st.button("🛡️ Rule Review", use_container_width=True, type=("primary" if current_view != "log" else "secondary")):
        st.query_params["view"] = "review"
        st.rerun()
with nav_col2:
    if st.button("📒 Reviewed Stories Log", use_container_width=True, type=("primary" if current_view == "log" else "secondary")):
        st.query_params["view"] = "log"
        st.rerun()

if current_view == "log":
    st.title("📒 Reviewed Stories Log")
    st.markdown("**Sequential record of all stories reviewed from this point forward. Click any Story Title to open the thread on XForum.**")

    if st.button("🔄 Refresh Log"):
        st.rerun()

    entries = load_review_log(github_token)
    if not entries:
        st.info("No stories have been reviewed yet since this log was created. Review a story on the Rule Review tab and it will appear here automatically as Sr. No 1.")
    else:
        table_md = "| Sr. No | Story link | TS name | Language of the story | date of story review |\n"
        table_md += "| :---: | :--- | :--- | :--- | :--- |\n"
        for item in entries:
            sr_no = item.get("sr_no", "")
            raw_title = str(item.get("title", "Untitled Story")).replace("|", "/").replace("[", "(").replace("]", ")")
            link = str(item.get("story_link", "")).strip()
            ts_name = str(item.get("ts_name", "Not provided")).replace("|", "/")
            lang = str(item.get("language", "Regional")).replace("|", "/")
            rev_date = str(item.get("review_date", "")).replace("|", "/")

            if link:
                story_cell = f"[{raw_title}]({link})"
            else:
                story_cell = raw_title
            table_md += f"| {sr_no} | {story_cell} | {ts_name} | {lang} | {rev_date} |\n"

        st.markdown(table_md)

    st.markdown("---")
    st.caption("Built by Clipmaster99 at Zero to Live, Future Proof India")
    st.stop()

# ---------------- MAIN RULE REVIEW VIEW ----------------
st.title("🛡️ Adult Forum Story Rule Breakage Agent")
st.markdown("**An agent for ME (the moderator) that turns the complete story into a context-aware, line-by-line rule breakdown against Rule A, Rule B, and Rule C.**")

if not api_key or api_key == "demo-mode":
    st.warning("⚠️ **Offline Fallback Mode Active:** Currently using basic context rules. For full human-level AI context reading across all Indian languages, add your free Google Gemini API key (or OpenAI/DeepSeek key) in Streamlit **Secrets** (`AI_API_KEY`).")
else:
    st.success("🟢 **Context-Aware AI Connected:** Using real AI language understanding for human-level moderation.")

# Upload story.txt directly from Downloads
uploaded_file = st.file_uploader(
    "📂 Upload story.txt from your Downloads folder (automatically checks all pages and builds your report):",
    type=["txt"]
)

# Sample loader
sample_story_demo = (
    "Story Title: Interfaith Romance in Delhi\n"
    "Thread Starter: SampleAuthor\n\n"
    "--- Page 1 ---\n\n"
    "Priya was wearing her sacred mangalsutra while sitting in the room. "
    "She spoke with her neighbor Rohan about their secret relationship. "
    "Later, they had passionate consensual sex in the bedroom until morning. "
    "Her friend said this was forced sex and almost like rape."
)

if "story_text" not in st.session_state:
    st.session_state["story_text"] = sample_story_demo

def load_sample():
    st.session_state["story_text"] = sample_story_demo

run_clicked = False
with st.expander("Or paste story text manually / test with a sample", expanded=False):
    col_btn, _ = st.columns([1, 4])
    with col_btn:
        st.button("📋 Load Test Sample Story", on_click=load_sample)

    story_input = st.text_area(
        "Enter or paste the complete member story to review (in any Indian language or English):",
        key="story_text",
        height=180
    )

    run_clicked = st.button("🚀 Run Rule Review", type="primary")

story_to_review = None
if uploaded_file is not None:
    story_to_review = uploaded_file.read().decode("utf-8", errors="replace")
    st.success(f"Loaded `{uploaded_file.name}` ({len(story_to_review):,} characters). Reviewing all pages now...")
elif run_clicked:
    if not story_input.strip():
        st.error("Please enter or paste a story to review.")
    else:
        story_to_review = story_input

if "review_cache" not in st.session_state:
    st.session_state["review_cache"] = {}
if "logged_hashes" not in st.session_state:
    st.session_state["logged_hashes"] = set()

if story_to_review:
    story_hash = hashlib.sha256((story_to_review + "|" + str(api_key[:8])).encode("utf-8")).hexdigest()
    if story_hash in st.session_state["review_cache"]:
        results = st.session_state["review_cache"][story_hash]
    else:
        progress_bar = st.progress(0, text="Starting context-aware review...")

        def update_progress(current_batch, total_batches, custom_msg=None):
            pct = min(1.0, (current_batch - 1) / max(1, total_batches))
            text = custom_msg if custom_msg else f"Reviewing batch {current_batch} of {total_batches} against Rule A, Rule B, and Rule C..."
            progress_bar.progress(pct, text=text)

        results = run_agent(
            story_to_review,
            api_key=api_key,
            base_url=base_url,
            model=model_name,
            progress_callback=update_progress
        )
        progress_bar.progress(1.0, text="Review complete!")
        if not results.get("ai_error"):
            st.session_state["review_cache"][story_hash] = results

    # Automatically log successful review once per session (skipping sample story)
    if not results.get("ai_error") and story_hash not in st.session_state["logged_hashes"]:
        meta = results["metadata"]
        if meta.get("thread_starter") != "SampleAuthor":
            append_review_entry(
                title=meta.get("title", "Not provided"),
                story_link=meta.get("story_link", ""),
                ts_name=meta.get("thread_starter", "Not provided"),
                language=meta.get("language", "Regional"),
                github_token=github_token
            )
            st.session_state["logged_hashes"].add(story_hash)

    st.markdown("---")

    # Summary metrics
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Total Infractions", results["total_violations"])
    col2.metric("Rule A (Interfaith)", results["rule_counts"]["Rule A"])
    col3.metric("Rule B (Underage)", results["rule_counts"]["Rule B"])
    col4.metric("Rule C (Other)", results["rule_counts"]["Rule C"])

    st.markdown("---")
    st.subheader("📋 Moderation Breakdown Report for Clipmaster99")

    report = results["final_report"]

    for section_name in SECTIONS:
        with st.container(border=True):
            st.markdown(f"### {section_name}")
            if section_name in report:
                st.markdown(report[section_name])
            else:
                st.write("Not enough information")

# Small footer
st.markdown("---")
st.caption("Built by Clipmaster99 at Zero to Live, Future Proof India")
