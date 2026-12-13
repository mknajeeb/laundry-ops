#!/bin/sh
# Fail closed before a deploy if a required secret is missing.
# Prints the variable name only. Never prints the value.
#
# GitHub Actions, a manual API zip publish, the Static Web Apps CLI, and an
# emergency release all use this same check. Export the secret in the shell
# or pass it as an Actions env var. Do not write it into the repository.
#
#   scripts/require_deploy_secret.sh WASHPRO_DEPLOY_TOKEN
#   scripts/require_deploy_secret.sh AZURE_STATIC_WEB_APPS_API_TOKEN_BRAVE_GROUND_0020C3210
set -u
name="${1:-}"
if [ -z "$name" ]; then
  echo "Usage: require_deploy_secret.sh ENV_VAR_NAME" >&2
  exit 2
fi
case "$name" in
  *[!A-Za-z0-9_]*)
    echo "Refusing an unsafe environment variable name." >&2
    exit 2
    ;;
esac
value="$(printenv "$name" 2>/dev/null || true)"
if [ -z "$value" ]; then
  echo "Deployment secret ${name} is not configured." >&2
  echo "Set it in the shell or in GitHub Actions. Do not print it and do not commit it." >&2
  exit 1
fi
echo "Deployment secret ${name} is configured."
