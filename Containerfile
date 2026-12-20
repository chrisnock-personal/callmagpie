FROM docker.io/library/python:3.14-slim
COPY pyproject.toml README.md /src/
COPY callmagpie /src/callmagpie
RUN pip install --no-cache-dir /src && rm -r /src
USER 10001
EXPOSE 8321
# Listens inside the container only. Publish it to this computer: -p 127.0.0.1:8321:8321
CMD ["callmagpie-web", "--host", "0.0.0.0"]
