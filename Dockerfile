FROM python:3.13-slim

WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir .

# jsveil parses untrusted files, so it does not run as root.
USER 1000:1000
WORKDIR /work
ENTRYPOINT ["jsveil"]
CMD ["--help"]
