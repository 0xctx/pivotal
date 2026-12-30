# Pins to look at

Written by tools/pins.py. Merge only after the Docker e2e passes with these pins.

- omp: 19.8.16 -> 19.9.0
- box: python@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 -> python@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2
- wrangler: wrangler 4.177.0 is out: run `npm install --package-lock-only wrangler@4.177.0` in data/wrangler/ and set the version
- lab: gpu/gpt-oss-20b not in the pinned OmniRoute catalog
