# Local model server (Phase 11 D1). The model directory exists in the image with its owner, so
# that a new named volume gets the same owner and the server can run without root.
FROM ollama/ollama:0.40.22@sha256:d7edb5650ebf7affccf385e66c64dd65c73bb4d49b8d56f9d1250f5873ffcc06
RUN --network=none install -d -o 10003 -g 10003 -m 0700 /models
USER 10003:10003
