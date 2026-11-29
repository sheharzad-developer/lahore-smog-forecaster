# Manual OpenAQ check scripts

One-off scripts for inspecting the OpenAQ API by hand. They are **not**
automated tests (the pytest suite lives in `backend/tests/`) and they make
real network requests using `OPENAQ_API_KEY` from `backend/.env`.

Run from the project root, for example:

    python backend/scripts/test_openaq.py
