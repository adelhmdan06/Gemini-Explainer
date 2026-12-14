# gemini-explainer-client

Python client for uploading presentations to the Gemini-Explainer Web API and polling for explanations.

## Editable Install

    pip install --editable .

## Example

    from gemini_explainer_client import ExplainerClient

    client = ExplainerClient("http://127.0.0.1:5000")
    uid = client.upload("presentation.pptx")
    status = client.status(uid)
    if status.is_done():
        print(status.explanation)
