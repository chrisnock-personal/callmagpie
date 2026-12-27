FROM docker.io/library/python:3.14-slim
# No install step: CallMagpie needs nothing but Python.
COPY --chmod=755 callmagpie /app/callmagpie
ENV PYTHONPATH=/app PYTHONDONTWRITEBYTECODE=1
# Nothing installs packages at run time, so pip (and the setuptools copy it vendors) is not needed.
RUN python -m pip uninstall -y pip
USER 10001
EXPOSE 8321
# Listens inside the container only. Publish it to this computer: -p 127.0.0.1:8321:8321
CMD ["python", "-m", "callmagpie.web", "--host", "0.0.0.0"]
