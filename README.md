# zipBoard SCORM Review — Demo UI

Dummy Streamlit UI prototype. No backend or API connected — upload, run, and download are placeholder controls only.

## Local setup

```bash
cd review_assistant_internal
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
mkdir -p logs data
streamlit run main.py --server.port 8080
```

Opens at http://localhost:8080.
