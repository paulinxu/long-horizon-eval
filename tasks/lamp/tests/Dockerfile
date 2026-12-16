FROM long-horizon-benchmark:harbor@sha256:a2b6e5b2aefa9af7eb55387ad60ee01e3b17176ce9d7bf186bdb741ac1690916 AS workshop
FROM python:3.11-slim-bookworm@sha256:0a310eeecf4e1f5a0743f9a6520c90c88d089c903ca5fd283f501e3a805f5f89
WORKDIR /tests
COPY --from=workshop /opt/benchmark/docker/harbor/verify.py ./
COPY test.sh ./
