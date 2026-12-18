# gemini-explainer-client

Python client package for the **Gemini-Explainer** Web API (Stage 3).

## Installation (editable)

```bash
cd client
pip install --editable .
```

## Usage

```python
from gemini_explainer_client import ExplainerClient

client = ExplainerClient("http://127.0.0.1:5000")

uid = client.upload("path/to/slides.pptx", email="alice@gmail.com")
status = client.status(uid)
if status.is_done():
    print(status.explanation)

latest = client.status(email="alice@gmail.com", filename="slides.pptx")
history = client.history("alice@gmail.com")
```
