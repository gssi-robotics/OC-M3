FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends graphviz \
    && rm -rf /var/lib/apt/lists/*

RUN python -m pip install --no-cache-dir streamlit pandas "neo4j>=5,<6" plotly graphviz openpyxl

WORKDIR /workspace
COPY app app
COPY query-lib query-lib
