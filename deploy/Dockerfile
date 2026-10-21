# syntax=docker/dockerfile:1
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    HOME=/tmp

# LibreOffice, Poppler, and Pillow are required by the DOCX preprocessing skill.
# Noto CJK prevents common Chinese text rendering failures in generated images.
RUN apt-get update \
    && apt-get install --no-install-recommends -y \
        libreoffice-core \
        libreoffice-draw \
        poppler-utils \
        fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir "uv>=0.6,<1" "Pillow>=10,<12"

WORKDIR /app

# Install application dependencies before copying the source so this layer can be cached.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Fail the image build when the SDK's matching Linux runtime wheel is absent.
# DeepSeekHarness resolves this bundled executable and starts it over stdio.
RUN .venv/bin/python -c "from importlib.metadata import version; from deepseek_harness_runtime import resolve_bundled_launch_args; runtime = resolve_bundled_launch_args()[0]; assert version('deepseek-harness-sdk') == version('deepseek-harness-runtime-bin'); assert runtime"

COPY src ./src
COPY init ./init
COPY doc-audit-integrate-skill ./doc-audit-integrate-skill
COPY tect-doc-structure-audit-skill ./tect-doc-structure-audit-skill
COPY deploy/docker-entrypoint.sh /usr/local/bin/docguard-entrypoint
COPY deploy/dsh-settings.yaml /opt/docguard-dsh-config/settings.yaml
COPY deploy/runtime-routes.json ./deploy/runtime-routes.json
COPY README.md ./
RUN uv sync --frozen --no-dev

# DSH customSkillDirs expects a directory whose direct children are Skill
# bundles. Reuse the canonical Skill through a fixed catalog link; Agent runs
# reference this catalog and never copy the Skill into their per-attempt cwd.
RUN mkdir -p /app/agent-skill-sets/docx-tech-architecture-audit/1.0.0 \
        /app/agent-skill-sets/docx-tech-format-audit/1.0.0 \
    && ln -s /app/doc-audit-integrate-skill \
        /app/agent-skill-sets/docx-tech-architecture-audit/1.0.0/docx-tech-architecture-audit \
    && ln -s /app/tect-doc-structure-audit-skill \
        /app/agent-skill-sets/docx-tech-format-audit/1.0.0/docx-tech-format-audit

# The bind-mounted runtime directory must be writable by this UID (see deploy/README.md).
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin docguard \
    && mkdir -p /var/lib/docguard \
    && sed -i 's/\r$//' /usr/local/bin/docguard-entrypoint \
        /app/doc-audit-integrate-skill/scripts/preprocess_attempt.sh \
        /app/tect-doc-structure-audit-skill/scripts/preprocess_attempt.sh \
    && chmod 0755 /usr/local/bin/docguard-entrypoint \
    && chown -R docguard:docguard /app /var/lib/docguard

USER docguard

EXPOSE 8000

ENTRYPOINT ["/usr/local/bin/docguard-entrypoint"]
CMD ["/app/.venv/bin/uvicorn", "docguard.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
