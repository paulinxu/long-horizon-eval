FROM long-horizon-benchmark:harbor@sha256:f6fcbec3ca5ddd06284d878828c01d0a1036e64614919780d1370d3949d2a36c AS workshop
FROM python:3.11-slim-bookworm@sha256:0a310eeecf4e1f5a0743f9a6520c90c88d089c903ca5fd283f501e3a805f5f89
RUN apt-get update && apt-get install -y --no-install-recommends curl git poppler-utils && rm -rf /var/lib/apt/lists/*
RUN useradd --create-home --shell /bin/bash agent && install -d -o agent -g agent /work
WORKDIR /work
ENV LHB_ENDPOINT=http://simulator:8080 NO_PROXY=simulator,localhost,127.0.0.1
COPY --from=workshop /opt/benchmark/src/long_horizon_benchmark/runtime/client.py ./
COPY --from=workshop /opt/benchmark/docs/robot-manual.md ./
COPY --from=workshop /opt/benchmark/docs/robot-media/ ./robot-media/
COPY --from=workshop /opt/benchmark/docs/tasks/desktop_pc/instruction.md /opt/benchmark/docs/tasks/desktop_pc/assembly-manual.pdf ./
