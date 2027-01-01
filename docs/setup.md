# Running Commerce LLM Lab

[Overview](../README.md) · [Model notes](../model/README.md) · [Agent notes](../agent/README.md)

| Goal | Requirements |
|---|---|
| Inspect saved results | Python 3.11 and `python replay.py` from the root |
| Run tests | Python dependencies below. No model weights or provider accounts. |
| Try the dashboard | Ollama, the base model, cached retrieval models and both APIs |
| Reproduce all comparisons | Three locally imported GGUF exports from the training notebook |

## 1. Install and test

These commands use PowerShell from the repository root. They work without activating the virtual environment. The first installation needs internet access.

```powershell
py -3.11 -m venv .venv
$python = (Resolve-Path '.\.venv\Scripts\python.exe').Path
& $python -m pip install -r '.\model\requirements.txt' -r '.\agent\requirements.txt'
& $python replay.py
Push-Location '.\model'
& $python -m scripts.validate_dataset
& $python -m pytest -q tests
Pop-Location
Push-Location '.\agent'
& $python -m pytest -q tests
Pop-Location
```

Both components use relative paths. Run their module commands from the indicated directory. The tests check archived outputs, schema and catalog parity, simulated provider results and checkout state. They do not retrain or require an API key.

## 2. Start the local model service

Install [Ollama](https://ollama.com/) for Windows. In the first PowerShell window, start a dedicated server with this project's model directory. Leave it open. If a server already manages these models on localhost port 11439, reuse it.

```powershell
$env:OLLAMA_HOST = '127.0.0.1:11439'
$env:OLLAMA_MODELS = Join-Path $PWD 'model\runtime\models'
ollama serve
```

Open a second PowerShell window at the root. Pull the original model and cache the embedding and reranking weights before enabling offline mode. This can take several minutes on the first run.

```powershell
$env:OLLAMA_HOST = '127.0.0.1:11439'
ollama pull 'qwen2.5:3b-instruct-q4_K_M'
$python = (Resolve-Path '.\.venv\Scripts\python.exe').Path
Set-Location '.\model'
& $python -c "from src.rag_engine import retrieve; print(retrieve('cart cap','ap2'))"
$env:HF_HUB_OFFLINE = '1'
& $python -m uvicorn src.serving_api:app --host 127.0.0.1 --port 8012
```

Open [available models](http://127.0.0.1:8012/v1/models) and [API docs](http://127.0.0.1:8012/docs). The base alias is `local_base`. The chat routes are `/v1/chat`, `/v1/chat/stream` and `/v1/chat/completions`. To test retrieval with just the base model, send this JSON to `POST /v1/rag/query`.

```json
{"model":"local_base","question":"cart cap","topic":"ap2","mode":"hybrid","generate":false}
```

Look for `ap2-1` in the evidence. Change `generate` to true to request a cited answer.

## 3. Start the buyer interface

Open a third PowerShell window at the root. Bind only to loopback. Keep the local demo enabled to disable paid inference, simulate payments and use the PIN fixture.

```powershell
$python = (Resolve-Path '.\.venv\Scripts\python.exe').Path
Set-Location '.\agent'
$env:LOCAL_DEMO = '1'
$env:SIMULATE_PAYMENTS = '1'
$env:FT_READY = 'auto'
$env:INFERENCE_URL = 'http://127.0.0.1:8012'
& $python -m uvicorn agent.api:app --host 127.0.0.1 --port 8013
```

Open the [buyer dashboard](http://127.0.0.1:8013/) and confirm the simulated payment banner. Select **Local base** if you only installed the base model. The REST API defaults to `local_ft`, so explicitly specify `local_base` for base-only requests.

1. Try **Order 1 x mouse under INR 1500 to PIN 110001**. Inspect the tool trace. If the model returns a valid plan, the review card should show ₹549.
2. Change the quantity to two, click **Edit** and check that the ID changes and the total becomes ₹1,098. Refresh the page to recover the pending review. Approve in simulation or cancel.
3. Try **Mujhe 1 x earbuds INR 1699 tak 110001 pe order kar do** and cancel.
4. Try **Order 11 units of mouse to 110001**. The server should block it before inference.

Live results vary by model. The measured traces use the tuned model. The dashboard reads the current run from `agent/reports/comparison.json`. A fresh clone has no working report. Use the [archived results](../agent/evidence/local/comparison.json) until you run the benchmark. Stop the servers you started with Ctrl+C.

## 4. Train and import the adapter

The repository includes the training data and logs. It excludes model weights, checkpoints and access tokens. From `model/` run `python -m scripts.package_colab` with the project dependencies installed. Keep the resulting `commerce.zip` for recovery of that run.

1. Upload [the notebook](../model/notebooks/colab_t4_guided.ipynb) and `commerce.zip` to a Colab T4 session. Use the separate training dependencies in the notebook. Review the code before mounting Drive.
2. Run sections 1–4. Set `USE_DRIVE` in section 3 if you need persistent checkpoints. Confirm the NF4 check, data counts and two-step smoke test.
3. Enable `FULL_TRAINING` in section 5. Run both configurations and compare validation loss in section 7.
4. Enable `EXPORT_GGUF` in section 8. Run sections 8–10. Download the Q4 bundle and extract its contents into `model/checkpoints/selected/`. For the full evaluation, download the two other GGUFs and matching Modelfiles before the runtime disconnects.
5. With the project Ollama process running, use the following commands from the repository root.

```powershell
Set-Location '.\model'
.\scripts\import_gguf.ps1 -Directory '.\checkpoints\selected' -VerifyOnly
.\scripts\import_gguf.ps1 -Directory '.\checkpoints\selected'
```

For all three tuned models, add `-All` to the import command after verifying the extra files against your own export. The Q4 bundle supplies selection.json. The importer can also use checksums.json for Q8 and FP16. Archived checksums belong to the published run and should never be substituted for checksums of a new training run.

| API alias | Ollama model |
|---|---|
| local_base | qwen2.5:3b-instruct-q4_K_M |
| local_ft | commerce-q4 |
| ft_q8 | commerce-q8 |
| ft_fp16 | commerce-f16 |

## Optional Docker Desktop setup

Keep the host Ollama process running on 11439. Compose builds both APIs, uses the local embedding cache and stores demo state in a named volume. Run from the root after caching retrieval weights.

```powershell
$env:LOCAL_DEMO = '1'
$env:HF_HUB_OFFLINE = '1'
docker compose -f '.\agent\docker-compose.yml' up -d --build
```

Check [model availability](http://127.0.0.1:8112/v1/models) before opening the [container dashboard](http://127.0.0.1:8113/). Docker Desktop must be able to reach the host through `host.docker.internal`. If it cannot, use the native setup. Stop the containers with `docker compose -f '.\agent\docker-compose.yml' stop`.

Keep private settings in a local `agent/.env` based on [the example](../agent/.env.example). The demo requires no provider secrets. Outside demo mode, a PIN can go to the postal service, product names to Serper and prompts to a configured paid backend. Use synthetic data.
