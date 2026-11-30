# lahore-smog-forecaster

## Installing Python dependencies

All Python requirements are pinned (Python 3.15). Use the file that matches what you need:

| Purpose | Command |
|---|---|
| Run the API and collectors | `pip install -r backend/requirements.txt` |
| Run the ML pipeline (training, evaluation, reports) | `pip install -r ml/requirements.txt` |
| Development: everything above plus pytest | `pip install -r backend/requirements-dev.txt` |

scikit-learn is pinned once, in `backend/requirements.txt`, and the other files reuse it:
the saved models can only be loaded with the scikit-learn version that trained them.

## Machine learning pipeline

Forecasting models, data collection, evaluation results and how to regenerate the data and model files that are not stored in Git are documented in [ml/README.md](ml/README.md).
