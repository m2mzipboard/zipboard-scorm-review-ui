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
from logging.handlers import TimedRotatingFileHandler

from fpdf import FPDF
from PIL import Image
import streamlit as st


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

LLM_MODELS = [
    "Gemini 2.0 Flash (Google)",
    "Claude Haiku 3 (Anthropic)",
]

RULE_FILTER_HELP = {
    "broken_internal_links": "Flags links that point to missing or nonexistent files.",
    "missing_resources": "Flags referenced resources such as images, scripts, or styles that are missing.",
    "missing_invalid_manifest": "Flags missing or invalid imsmanifest.xml files.",
    "placeholder_text": "Flags placeholder text such as TBD, TODO, or Lorem Ipsum.",
    "placeholder_images": "Flags likely placeholder or sample images.",
    "empty_content": "Flags screens or text blocks with little or no meaningful content.",
}

LLM_FILTER_HELP = {
    "grammar_error": "Flags grammar, spelling, or punctuation issues.",
    "clarity_issue": "Flags wording that may be confusing or unclear.",
    "terminology_inconsistency": "Flags inconsistent naming for the same concept.",
    "awkward_phrasing": "Flags unnatural or overly clunky wording.",
    "style_inconsistency": "Flags tone or formatting inconsistencies.",
    "redundant_content": "Flags repeated or unnecessary content.",
}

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
            label = key.replace("_", " ").title()
            label = label.replace("Llm", "LLM").replace("Scorm", "SCORM")
            meta_fields.append((label, str(report[key])))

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

    with st.container(border=True):
        hdr_col, sev_col, type_col = st.columns([3, 1, 1])
        with hdr_col:
            header = f"**#{flag_num}**" if flag_num else ""
            if loc_str:
                header += f" — {loc_str}" if header else loc_str
            st.markdown(header or "Flag")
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
        content = flag.get("content", {})

        lines.append(f"### #{num} — {issue} [{sev}] ({check})")
        if loc_str:
            lines.append(f"**Location:** {loc_str}")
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


def _generate_stub_report(filename, model):
    """Dummy report for UI preview. Remove when backend is connected."""
    return {
        "generated_at": datetime.datetime.now().isoformat(),
        "package_name": filename,
        "scorm_version": "2004",
        "llm_used": model,
        "summary": {
            "total_flags": 7,
            "rule_based_flags": 3,
            "llm_flags": 4,
        },
        "flags": [
            {
                "flag_number": 1,
                "issue_type": "broken_internal_links",
                "issue_severity": "high",
                "issue_check_type": "rule",
                "location": {"course_section": "3. Module Content", "screen_title": "3.1 Introduction"},
                "rationale": "Link points to nonexistent file within the SCORM package.",
                "content": {"original_text": '<a href="missing_page.html">Click here</a>',
                            "suggested_fix": "Update href to a valid file path or remove the link."},
            },
            {
                "flag_number": 2,
                "issue_type": "placeholder_text",
                "issue_severity": "medium",
                "issue_check_type": "rule",
                "location": {"course_section": "4. Assessment", "screen_title": "4.2 Quiz"},
                "rationale": "Placeholder text detected in content area.",
                "content": {"original_text": "Lorem ipsum dolor sit amet, consectetur adipiscing elit.",
                            "suggested_fix": "Replace with actual quiz instructions."},
            },
            {
                "flag_number": 3,
                "issue_type": "empty_content",
                "issue_severity": "medium",
                "issue_check_type": "rule",
                "location": {"course_section": "6. Resources", "screen_title": "6.1 Additional Reading"},
                "rationale": "Screen contains no meaningful text content.",
                "content": {"original_text": "<p></p>",
                            "suggested_fix": "Add resource content or remove empty screen."},
            },
            {
                "flag_number": 4,
                "issue_type": "grammar_error",
                "issue_severity": "low",
                "issue_check_type": "llm",
                "location": {"course_section": "2. Pre-Course Assessment", "screen_title": "2.2 Assessment"},
                "rationale": "Pronoun error: 'you' should be 'your'.",
                "content": {"original_text": "Asking for feedback from colleagues regarding you own behaviors.",
                            "suggested_fix": "Asking for feedback from colleagues regarding your own behaviors."},
            },
            {
                "flag_number": 5,
                "issue_type": "awkward_phrasing",
                "issue_severity": "low",
                "issue_check_type": "llm",
                "location": {"course_section": "5. Summary", "screen_title": "5.1 Review"},
                "rationale": "Stilted phrasing that could be simplified.",
                "content": {"original_text": "The below instructions should be followed in a careful manner.",
                            "suggested_fix": "Follow the instructions below carefully."},
            },
            {
                "flag_number": 6,
                "issue_type": "redundant_content",
                "issue_severity": "low",
                "issue_check_type": "llm",
                "location": {"course_section": "1. Welcome", "screen_title": "1.1 Getting Started"},
                "rationale": "'collaborate together' is redundant — 'collaborate' already implies togetherness.",
                "content": {"original_text": "Let's collaborate together on this project.",
                            "suggested_fix": "Let's collaborate on this project."},
            },
            {
                "flag_number": 7,
                "issue_type": "clarity_issue",
                "issue_severity": "low",
                "issue_check_type": "llm",
                "location": {"course_section": "3. Module Content", "screen_title": "3.4 Key Concepts"},
                "rationale": "Ambiguous pronoun — unclear what 'it' refers to.",
                "content": {"original_text": "When the learner completes the module, it will be available for review.",
                            "suggested_fix": "When the learner completes the module, the completed work will be available for review."},
            },
        ],
        "pattern_suggestions": [
            {
                "id": 1,
                "issue_type": "grammar_error",
                "original": "Asking for feedback regarding you own behaviors.",
                "fixed": "Asking for feedback regarding your own behaviors.",
                "confidence": 0.92,
            },
            {
                "id": 2,
                "issue_type": "awkward_phrasing",
                "original": "The below instructions should be followed in a careful manner.",
                "fixed": "Follow the instructions below carefully.",
                "confidence": 0.78,
            },
            {
                "id": 3,
                "issue_type": "redundant_content",
                "original": "Let's collaborate together on this.",
                "fixed": "Let's collaborate on this.",
                "confidence": 0.88,
            },
        ],
    }


# -------------------------------------------------------------------------------------------
#                             Main
# -------------------------------------------------------------------------------------------
def main():

    app = Gui()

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
        include_rule = st.checkbox(
            "Include rule-based checks",
            value=True,
            help="Show issues detected through predefined rule-based validation, such as broken links, missing resources, placeholder text, and empty content.",
        )
        include_llm = st.checkbox(
            "Include LLM-based checks",
            value=True,
            help="Show issues detected by the language model, such as grammar, clarity, terminology, awkward phrasing, style inconsistency, and redundancy.",
        )

        allowed_types = set()

        st.subheader("Rule-Based Issues")
        for key, label in RULE_BASED_ISSUES.items():
            if st.checkbox(
                label,
                value=True,
                key=f"rule_{key}",
                help=RULE_FILTER_HELP.get(key),
                disabled=not include_rule,
            ):
                allowed_types.add(key)

        st.subheader("LLM-Based Issues")
        for key, label in LLM_BASED_ISSUES.items():
            if st.checkbox(
                label,
                value=True,
                key=f"llm_{key}",
                help=LLM_FILTER_HELP.get(key),
                disabled=not include_llm,
            ):
                allowed_types.add(key)

    # Main panel — logo
    logo_path = app.current_dir / "images/zipBoard.png"
    if os.path.exists(logo_path):
        image = Image.open(logo_path)
        new_image = image.resize((600, 48))
        st.image(new_image)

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
        data_dir = app.current_dir / "data"
        data_dir.mkdir(exist_ok=True)
        bytes_data = files.read()
        with open(data_dir / files.name, "wb") as f:
            f.write(bytes_data)

        with st.spinner("Running analysis pipeline..."):
            # TODO: replace with POST to backend API and handle response
            time.sleep(1)
            st.session_state["report"] = _generate_stub_report(files.name, selected_model)

        if st.session_state["report"] is not None:
            st.success("Analysis complete.")
            logger.info("Analysis complete for %s", files.name)
            st.rerun()
        else:
            st.warning("No report returned. Connect the backend API to generate real reports.")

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

    # # Feedback
    # st.divider()
    # st.subheader("Pattern Suggestions (Feedback)")
    # st.write(
    #     "The LLM may suggest new reusable patterns from this analysis. "
    #     "Review each suggestion below and accept or reject it. "
    #     "Accepted patterns will be added to the patterns library for future use."
    # )

    # suggestions = []
    # if report is not None:
    #     suggestions = report.get("pattern_suggestions", [])

    # if len(suggestions) == 0:
    #     st.info("No pattern suggestions yet. Run an analysis to see LLM-suggested patterns.")
    # else:
    #     for i, suggestion in enumerate(suggestions):
    #         s_id = suggestion.get("id", i + 1)
    #         s_type = suggestion.get("issue_type", "unknown")
    #         s_conf = suggestion.get("confidence", 0)
    #         s_orig = suggestion.get("original", "")
    #         s_fix = suggestion.get("fixed", suggestion.get("suggested_fix", ""))

    #         with st.container(border=True):
    #             st.markdown(f"**Suggestion {s_id}** — `{s_type}` (confidence: {s_conf:.0%})")

    #             col_orig, col_fix = st.columns(2)
    #             with col_orig:
    #                 st.markdown("**Original**")
    #                 st.write(s_orig)
    #             with col_fix:
    #                 st.markdown("**Suggested Fix**")
    #                 st.write(s_fix)

    #             btn_accept, btn_reject, _ = st.columns([1, 1, 4])
    #             with btn_accept:
    #                 if st.button("Accept", key=f"accept_{s_id}", type="primary", use_container_width=True):
    #                     st.success(f"Suggestion {s_id} accepted.")
    #                     logger.info("Suggestion %s accepted", s_id)
    #             with btn_reject:
    #                 if st.button("Reject", key=f"reject_{s_id}", use_container_width=True):
    #                     st.warning(f"Suggestion {s_id} rejected.")
    #                     logger.info("Suggestion %s rejected", s_id)


if __name__ == "__main__":
    main()
