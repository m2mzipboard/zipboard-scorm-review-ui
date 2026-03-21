"""

Web interface of zipBoard SCORM review...

Authors: M2M

Requires:
    * Python 3: e.g. version 3.14
    * Streamlit API: To install Streamlit, run pip install streamlit

Modifications:
    * 2026-02-20 - initialize (layout, code structure, file upload tool, ...)
    * 2026-02-26 - first draft
    * 2026-02-25 - restructured layout: controls in main panel, filters in sidebar,
                   feedback system, real descriptions

"""

import configparser
import datetime
import io
import json
import logging
import os
import pathlib
import re
import time
import requests
from logging.handlers import TimedRotatingFileHandler

from fpdf import FPDF
from PIL import Image
import streamlit as st

def _get_setting(name, default=""):
    if name in st.secrets:
        return st.secrets[name]
    return os.getenv(name, default)


def check_password():
    if "password_correct" not in st.session_state:
        st.session_state.password_correct = False

    if not st.session_state.password_correct:
        pwd = st.text_input("Enter password to access the demo", type="password")

        if pwd == _get_setting("APP_PASSWORD", ""):
            st.session_state.password_correct = True
            st.rerun()
        elif pwd:
            st.error("Incorrect password")

        st.stop()


logger = logging.getLogger(__name__)

RULE_BASED_ISSUES = {
    "broken_internal_links": "Broken Internal Links",
    "missing_resources": "Missing Resources",
    "missing_invalid_manifest": "Missing/Invalid Manifest",
    "placeholder_text": "Placeholder Text",
    "placeholder_images": "Placeholder Images",
    "empty_content": "Empty Content",
}

LLM_BASED_ISSUES = {
    "grammar_error": "Grammar Error",
    "clarity_issue": "Clarity Issue",
    "terminology_inconsistency": "Terminology Inconsistency",
    "awkward_phrasing": "Awkward Phrasing",
    "style_inconsistency": "Style Inconsistency",
    "redundant_content": "Redundant Content",
}

ALL_ISSUE_LABELS = {**RULE_BASED_ISSUES, **LLM_BASED_ISSUES}
SEVERITY_COLORS = {"high": "red", "medium": "yellow", "low": "green"}
SEVERITY_RGB = {"high": (220, 50, 50), "medium": (210, 180, 20), "low": (34, 139, 34)}

MODEL_OPTIONS = {
    "Gemini 3.1 Flash Lite (Google)": ("google", "gemini-3.1-flash-lite"),
    "Claude 3 Haiku (Anthropic)": ("anthropic", "claude-3-haiku"),
}
LLM_MODELS = list(MODEL_OPTIONS.keys())


#  -------------------------------------------------------------------------------------------
# Gui class
#  -------------------------------------------------------------------------------------------
class Gui:

    def __init__(self, config_file=None):
        self.current_dir = pathlib.Path(__file__).parent

        favicon_file = (self.current_dir / "images/favicon.png").resolve()
        st.set_page_config(
            page_title="zipBoard SCORM Review",
            page_icon=favicon_file if os.path.exists(favicon_file) else None,
            layout="wide",
            initial_sidebar_state="expanded",
            menu_items=None,
        )

        styles_path = (self.current_dir / "css/styles.css").resolve()
        if os.path.exists(styles_path):
            with open(styles_path) as css:
                st.html(f"<style>{css.read()}</style>")

        self.config_file = config_file
        if self.config_file is None:
            self.config_file = (self.current_dir / "config/config.ini").resolve()

        self.config = self.__config()

    def __config(self):
        if self.config_file is not None:
            config = configparser.ConfigParser()
            config.read(self.config_file)
        else:
            config = None
        return config


def _sanitize_pdf_text(text):
    """Make text safe for PDF (Helvetica/latin-1)."""
    replacements = {
        "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
        "\u2013": "-", "\u2014": "--", "\u2026": "...", "\u00a0": " ",
        "\u203a": ">", "\u2039": "<",
    }
    for old, new in replacements.items():
        text = text.replace(old, new)
    return text.encode("latin-1", errors="replace").decode("latin-1")


def _filter_flags(flags, include_rule, include_llm, allowed_types):
    """Apply sidebar filters to flag list."""
    filtered = []
    for flag in flags:
        check_type = flag.get("issue_check_type", "")
        issue_type = flag.get("issue_type", "")

        if check_type == "rule" and not include_rule:
            continue
        if check_type == "llm" and not include_llm:
            continue
        if issue_type not in allowed_types:
            continue

        filtered.append(flag)
    return filtered


def _render_report(report, include_rule, include_llm, allowed_types):
    """Display report with filters applied."""
    # Metadata
    meta_fields = []
    for key in ("package_name", "scorm_version", "llm_used"):
        if key in report:
            meta_fields.append((key.replace("_", " ").title(), str(report[key])))

    if meta_fields:
        cols = st.columns(len(meta_fields))
        for col, (label, value) in zip(cols, meta_fields):
            col.metric(label, value)

    summary = report.get("summary", {})
    if summary:
        parts = []
        if "total_flags" in summary:
            parts.append(f"Total flags: {summary['total_flags']}")
        if "rule_based_flags" in summary:
            parts.append(f"Rule-based: {summary['rule_based_flags']}")
        if "llm_flags" in summary:
            parts.append(f"LLM: {summary['llm_flags']}")
        generated = report.get("generated_at", "")
        if generated:
            parts.append(f"Generated: {generated}")
        st.caption("  |  ".join(parts))

    flags = report.get("flags", [])
    visible = _filter_flags(flags, include_rule, include_llm, allowed_types)

    if len(flags) > 0 and len(visible) == 0:
        st.warning("All flags are hidden by the current filters. Adjust the sidebar to see results.")
    elif len(visible) == 0:
        st.write("No flags in this report.")
    else:
        st.write(f"Showing **{len(visible)}** of **{len(flags)}** flags")

        # Downloads
        dl1, dl2, dl3 = st.columns(3)
        filtered_report = {**report, "flags": visible}
        report_json = json.dumps(filtered_report, indent=2, default=str)
        pkg = report.get("package_name", "report").replace(".zip", "")

        dl1.download_button("Download JSON", data=report_json, file_name=f"{pkg}_report.json",
                            mime="application/json", use_container_width=True)
        dl2.download_button("Download Markdown", data=_report_to_markdown(filtered_report),
                            file_name=f"{pkg}_report.md", mime="text/markdown", use_container_width=True)
        dl3.download_button("Download PDF", data=_report_to_pdf(filtered_report),
                            file_name=f"{pkg}_report.pdf", mime="application/pdf",
                            use_container_width=True)

        with st.container(key="report_scroll"):
            for flag in visible:
                _render_flag(flag)


def _render_flag(flag):
    """Display one flag card."""
    issue_type = flag.get("issue_type", "unknown")
    severity = flag.get("issue_severity", "")
    check_type = flag.get("issue_check_type", "")
    flag_num = flag.get("flag_number", "")
    rationale = flag.get("rationale", "")
    location = flag.get("location", {})
    content = flag.get("content", {})

    color = SEVERITY_COLORS.get(severity, "gray")
    check_label = "Rule-based" if check_type == "rule" else "LLM"
    type_label = ALL_ISSUE_LABELS.get(issue_type, issue_type.replace("_", " ").title())

    loc_parts = [v for v in [location.get("course_section"), location.get("screen_title")] if v]
    loc_str = " › ".join(loc_parts) if loc_parts else ""
    file_path = location.get("file", "")
    line_num = location.get("line_number")

    with st.container(border=True):
        hdr_col, sev_col, type_col = st.columns([3, 1, 1])
        with hdr_col:
            header = f"**#{flag_num}**" if flag_num else ""
            if loc_str:
                header += f" — {loc_str}" if header else loc_str
            st.markdown(header or "Flag")
            if file_path:
                file_label = f"`{file_path}`"
                if line_num:
                    file_label += f" (line {line_num})"
                st.caption(file_label)
        with sev_col:
            if severity:
                st.markdown(f":{color}[{severity.upper()}]")
        with type_col:
            st.markdown(f"`{check_label}`")

        st.markdown(f"**Issue:** {type_label}")
        if rationale:
            st.markdown(f"**Rationale:** {rationale}")

        original = content.get("original_text", "")
        fix = content.get("suggested_fix", "")
        if original or fix:
            orig_col, fix_col = st.columns(2)
            with orig_col:
                st.text_area("Original", value=original, height=80, disabled=True,
                             key=f"orig_{flag_num}_{id(flag)}")
            with fix_col:
                st.text_area("Suggested Fix", value=fix, height=80, disabled=True,
                             key=f"fix_{flag_num}_{id(flag)}")

        extra_keys = set(flag.keys()) - {"flag_number", "issue_type", "issue_severity",
                                          "issue_check_type", "rationale", "location", "content"}
        if extra_keys:
            with st.expander("Additional fields"):
                for k in sorted(extra_keys):
                    st.markdown(f"**{k}:** {flag[k]}")


def _report_to_markdown(report):
    """Report dict -> Markdown string."""
    lines = ["# SCORM Review Report", ""]
    for key in ("package_name", "scorm_version", "llm_used", "generated_at"):
        if key in report:
            lines.append(f"- **{key.replace('_', ' ').title()}:** {report[key]}")

    summary = report.get("summary", {})
    if summary:
        lines.extend(["", "## Summary"])
        for k, v in summary.items():
            lines.append(f"- **{k.replace('_', ' ').title()}:** {v}")

    flags = report.get("flags", [])
    lines.extend(["", f"## Flags ({len(flags)})", ""])
    for flag in flags:
        num = flag.get("flag_number", "?")
        issue = flag.get("issue_type", "unknown").replace("_", " ").title()
        sev = flag.get("issue_severity", "").upper()
        check = "Rule-based" if flag.get("issue_check_type") == "rule" else "LLM"
        loc = flag.get("location", {})
        loc_str = " › ".join(v for v in [loc.get("course_section"), loc.get("screen_title")] if v)
        file_path = loc.get("file", "")
        line_num = loc.get("line_number")
        content = flag.get("content", {})

        lines.append(f"### #{num} — {issue} [{sev}] ({check})")
        if loc_str:
            lines.append(f"**Location:** {loc_str}")
        if file_path:
            file_ref = f"`{file_path}`"
            if line_num:
                file_ref += f" (line {line_num})"
            lines.append(f"**File:** {file_ref}")
        if flag.get("rationale"):
            lines.append(f"**Rationale:** {flag['rationale']}")
        if content.get("original_text"):
            lines.append(f"**Original:** {content['original_text']}")
        if content.get("suggested_fix"):
            lines.append(f"**Fix:** {content['suggested_fix']}")
        lines.append("")

    return "\n".join(lines)


def _report_to_pdf(report):
    """Report dict -> PDF bytes."""
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=20)
    pdf.add_page()

    pdf.set_font("Helvetica", "B", 18)
    pdf.cell(0, 12, "SCORM Review Report", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)

    pdf.set_font("Helvetica", "", 10)
    for key in ("package_name", "scorm_version", "llm_used", "generated_at"):
        if key in report:
            label = key.replace("_", " ").title()
            pdf.cell(0, 6, f"{label}: {report[key]}", new_x="LMARGIN", new_y="NEXT")

    summary = report.get("summary", {})
    if summary:
        pdf.ln(4)
        pdf.set_font("Helvetica", "B", 13)
        pdf.cell(0, 8, "Summary", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 10)
        for k, v in summary.items():
            pdf.cell(0, 6, f"{k.replace('_', ' ').title()}: {v}", new_x="LMARGIN", new_y="NEXT")

    flags = report.get("flags", [])
    pdf.ln(4)
    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(0, 8, f"Flags ({len(flags)})", new_x="LMARGIN", new_y="NEXT")

    for flag in flags:
        num = flag.get("flag_number", "?")
        issue = flag.get("issue_type", "unknown").replace("_", " ").title()
        sev = flag.get("issue_severity", "")
        check = "Rule-based" if flag.get("issue_check_type") == "rule" else "LLM"
        loc = flag.get("location", {})
        loc_str = " > ".join(v for v in [loc.get("course_section"), loc.get("screen_title")] if v)
        file_path = loc.get("file", "")
        line_num = loc.get("line_number")
        content = flag.get("content", {})

        pdf.ln(3)
        pdf.set_draw_color(200, 200, 200)
        pdf.line(pdf.get_x(), pdf.get_y(), pdf.get_x() + pdf.epw, pdf.get_y())
        pdf.ln(3)

        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(0, 7, f"#{num}  {issue}", new_x="LMARGIN", new_y="NEXT")

        pdf.set_font("Helvetica", "", 9)
        r, g, b = SEVERITY_RGB.get(sev, (100, 100, 100))
        pdf.set_text_color(r, g, b)
        pdf.cell(30, 5, sev.upper())
        pdf.set_text_color(0, 0, 0)
        pdf.cell(0, 5, f"  |  {check}", new_x="LMARGIN", new_y="NEXT")

        if loc_str:
            pdf.set_font("Helvetica", "I", 9)
            pdf.cell(0, 5, f"Location: {loc_str}", new_x="LMARGIN", new_y="NEXT")
        if file_path:
            file_ref = f"File: {file_path}"
            if line_num:
                file_ref += f" (line {line_num})"
            pdf.set_font("Helvetica", "I", 9)
            pdf.cell(0, 5, _sanitize_pdf_text(file_ref), new_x="LMARGIN", new_y="NEXT")

        if flag.get("rationale"):
            pdf.set_font("Helvetica", "", 9)
            pdf.set_x(pdf.l_margin)
            pdf.multi_cell(pdf.epw, 5, _sanitize_pdf_text(f"Rationale: {flag['rationale']}"))

        if content.get("original_text"):
            pdf.set_font("Helvetica", "", 9)
            pdf.set_fill_color(245, 245, 245)
            pdf.set_x(pdf.l_margin)
            pdf.multi_cell(pdf.epw, 5, _sanitize_pdf_text(f"Original: {content['original_text']}"), fill=True)

        if content.get("suggested_fix"):
            pdf.set_font("Helvetica", "", 9)
            pdf.set_fill_color(235, 250, 235)
            pdf.set_x(pdf.l_margin)
            pdf.multi_cell(pdf.epw, 5, _sanitize_pdf_text(f"Fix: {content['suggested_fix']}"), fill=True)

    buf = io.BytesIO()
    pdf.output(buf)
    return buf.getvalue()

# -------------------------------------------------------------------------------------------
#                             Main
# -------------------------------------------------------------------------------------------
def main():

    app = Gui()
    check_password()

    # Logging
    log_format = "%(asctime)s - %(levelname)s - %(message)s"
    log_dir = app.current_dir / "logs"
    log_dir.mkdir(exist_ok=True)
    handler = TimedRotatingFileHandler(
        log_dir / ("zipBoard_SCORM_Review__%s.log" % datetime.datetime.now().strftime("%Y-%m-%d")),
        when="midnight",
        interval=1,
    )
    handler.setLevel(logging.INFO)
    handler.setFormatter(logging.Formatter(log_format))
    handler.suffix = "%Y%m%d"
    handler.extMatch = re.compile(r"^\d{8}$")
    logger.addHandler(handler)
    logger.info("Starting ...")

    if "report" not in st.session_state:
        st.session_state["report"] = None

    # Sidebar
    with st.sidebar:
        st.image(str(app.current_dir / "images" / "zipBoard_logo.png"), width=120)

        st.header("Configuration")

        selected_model = st.selectbox("LLM Model", LLM_MODELS, index=0)

        st.divider()
        st.header("Report Filters")

        st.subheader("Check Types")
        include_rule = st.checkbox("Include rule-based checks", value=True)
        include_llm = st.checkbox("Include LLM-based checks", value=True)

        allowed_types = set()

        st.subheader("Rule-Based Issues")
        for key, label in RULE_BASED_ISSUES.items():
            if st.checkbox(label, value=True, key=f"rule_{key}"):
                allowed_types.add(key)

        st.subheader("LLM-Based Issues")
        for key, label in LLM_BASED_ISSUES.items():
            if st.checkbox(label, value=True, key=f"llm_{key}"):
                allowed_types.add(key)

    # Main panel — logo
    logo_path = app.current_dir / "images/zipBoard.png"
    if os.path.exists(logo_path):
        image = Image.open(logo_path)
        new_image = image.resize((600, 48))
        st.image(new_image)

    st.subheader("zipBoard SCORM Review Demo")
    st.write(
        "Upload a SCORM package (.zip) to automatically analyze it for content quality issues. "
        "The tool runs rule-based checks (broken links, placeholders, empty content, etc.) and "
        "LLM-based checks (grammar, clarity, terminology, phrasing, style, redundancy) to produce "
        "a detailed review report."
    )

    with st.expander("How it works", expanded=False):
        st.write(
            "**1. Upload** a SCORM .zip file below.\n\n"
            "**2. Select** your LLM model in the sidebar.\n\n"
            "- **Gemini 2.0 Flash (Google):** Faster and more cost-efficient. Good for quick scans and basic content issues.\n"
            "- **Claude Haiku 3 (Anthropic):** Stronger reasoning and language understanding. Better for nuanced writing issues but may be slightly slower.\n\n"
            "**3. Click Run Analysis** to start the pipeline: the system extracts content, "
            "runs rule-based and LLM-based checkers, and generates a report.\n\n"
            "**4. View** the report in the panel below. Use sidebar filters to show/hide "
            "specific check types or issue categories.\n\n"
            "**5. Download** the report as JSON, Markdown, or PDF.\n\n"
            "**6. Review** any LLM pattern suggestions in the Feedback section and accept or reject them."
        )

    st.markdown("### Issue Severity Levels")
    st.markdown(
        "- **High Priority** — Critical structural issues that may break the course or prevent it from loading correctly (e.g., broken links, missing resources, invalid manifest).\n"
        "- **Medium Priority** — Content quality issues that should be fixed before publishing (e.g., placeholder text, placeholder images, empty content).\n"
        "- **Low Priority** — Writing and style improvements that enhance clarity and consistency (e.g., grammar errors, awkward phrasing, redundant content)."
    )

    st.divider()

    # Controls
    st.subheader("Controls")

    files = st.file_uploader("Upload SCORM package", type=["zip"], accept_multiple_files=False)

    run_disabled = files is None
    with st.container(key="run_btn_wrapper"):
        run_clicked = st.button(
            "Run Analysis",
            disabled=run_disabled,
            type="primary",
        )

        if st.session_state["report"] is not None:
            reset_clicked = st.button("Start New Analysis")
        else:
            reset_clicked = False

    if reset_clicked:
        st.session_state["report"] = None
        st.rerun()

    if files is not None and run_clicked:
        llm_provider, llm_model = MODEL_OPTIONS[selected_model]
        api_base = _get_setting("API_BASE_URL", "http://127.0.0.1:8001")
        api_key = _get_setting("API_KEY", "")

        with st.spinner("Running analysis pipeline..."):
            try:
                file_bytes = files.getvalue()

                headers = {}
                if api_key:
                    headers["X-API-Key"] = api_key

                response = requests.post(
                    f"{api_base}/api/v1/analyze",
                    files={
                        "file": (files.name, file_bytes, "application/zip"),
                    },
                    data={
                        "llm_provider": llm_provider,
                        "llm_model": llm_model,
                        "temperature": "0.2",
                        "max_tokens": "4096",
                        "include_rule_results": "true",
                        "include_llm_results": "true",
                    },
                    headers=headers,
                    timeout=300,
                )

                if response.status_code == 200:
                    payload = response.json()
                    st.session_state["report"] = payload.get("report")
                    st.success("Analysis complete.")
                    logger.info("Analysis complete for %s", files.name)
                else:
                    st.session_state["report"] = None
                    st.error(f"Analysis failed: {response.text}")
                    logger.warning("Analyze API call failed: %s", response.text)

            except requests.exceptions.RequestException as exc:
                st.session_state["report"] = None
                st.error(f"Could not reach the API: {exc}")
                logger.warning("Analyze API call failed: %s", exc)

    # Report
    st.divider()
    st.subheader("Report")
    st.write(
        "The report summarizes issues detected in the SCORM package, including rule-based checks "
        "(e.g., broken links, missing resources) and LLM-based checks (e.g., grammar, clarity, "
        "terminology, phrasing)."
    )

    report = st.session_state.get("report")

    if report is None:
        st.info("Upload a SCORM package and click **Run Analysis** to generate a report.")

    if report is not None:
        _render_report(report, include_rule, include_llm, allowed_types)

    # Pattern management
    st.divider()
    st.subheader("Add Pattern to Library")
    st.write(
        "Manually add a reusable pattern to the LLM patterns library. "
        "Patterns help the system learn from corrections and improve future reviews."
    )

    with st.form("add_pattern_form", clear_on_submit=True):
        pat_type = st.selectbox(
            "Issue type",
            list(LLM_BASED_ISSUES.keys()),
            format_func=lambda k: LLM_BASED_ISSUES.get(k, k),
        )
        col_orig, col_fix = st.columns(2)
        with col_orig:
            pat_original = st.text_area("Original text", height=100, placeholder="The problematic text...")
        with col_fix:
            pat_fixed = st.text_area("Corrected text", height=100, placeholder="The corrected version...")
        pat_desc = st.text_input("Description (optional)", placeholder="Brief explanation of the pattern")

        submitted = st.form_submit_button("Add Pattern", type="primary", use_container_width=True)

        if submitted:
            if not pat_original.strip() or not pat_fixed.strip():
                st.error("Both original and corrected text are required.")
            else:
                api_base = os.getenv("API_BASE_URL", "http://localhost:8001")
                api_key = os.getenv("API_KEY", "")
                try:
                    import requests as req_lib
                    headers = {}
                    if api_key:
                        headers["X-API-Key"] = api_key
                    resp = req_lib.post(
                        f"{api_base}/api/v1/patterns",
                        json={
                            "issue_type": pat_type,
                            "original": pat_original.strip(),
                            "fixed": pat_fixed.strip(),
                            "description": pat_desc.strip(),
                        },
                        headers=headers,
                        timeout=10,
                    )
                    if resp.status_code == 200:
                        st.success("Pattern added to the library.")
                        logger.info("Pattern added: type=%s", pat_type)
                    else:
                        st.error(f"Failed to add pattern: {resp.text}")
                        logger.warning("Pattern add failed: %s", resp.text)
                except Exception as exc:
                    st.error(f"Could not reach the API: {exc}")
                    logger.warning("Pattern API call failed: %s", exc)


if __name__ == "__main__":
    main()
