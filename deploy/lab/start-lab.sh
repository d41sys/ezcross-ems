#!/usr/bin/env bash
# Fail-closed launcher for the ezcross-ems / DigiRES lab server stack.
#
# Usage:
#   ./deploy/lab/start-lab.sh [--check | --dry-run] [--env-file PATH]
#
# Validates that deploy/lab/.env.lab exists and that every required secret is
# configured with a non-placeholder value before invoking Docker Compose.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
COMPOSE_FILE="${REPO_ROOT}/compose.lab.yml"
ENV_FILE="${LAB_ENV_FILE:-${SCRIPT_DIR}/.env.lab}"
CHECK_ONLY=0

usage() {
    cat <<'EOF'
Usage: start-lab.sh [--check | --dry-run] [--env-file PATH]

Options:
  --check, --dry-run   Validate .env.lab and print the docker compose command without starting containers.
  --env-file PATH      Path to the lab environment file (default: deploy/lab/.env.lab or $LAB_ENV_FILE).
  -h, --help           Show this help message.
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --check|--dry-run)
            CHECK_ONLY=1
            shift
            ;;
        --env-file)
            if [[ $# -lt 2 ]]; then
                echo "ERROR: --env-file requires a path argument." >&2
                exit 2
            fi
            ENV_FILE="$2"
            shift 2
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "ERROR: Unknown argument: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
done

if [[ ! -f "${COMPOSE_FILE}" ]]; then
    echo "ERROR: Compose file not found: ${COMPOSE_FILE}" >&2
    exit 1
fi

if [[ ! -f "${ENV_FILE}" ]]; then
    echo "ERROR: Lab environment file not found: ${ENV_FILE}" >&2
    echo "Copy deploy/lab/.env.lab.example to deploy/lab/.env.lab and fill in all required secrets." >&2
    exit 1
fi

# Parse KEY=VALUE lines safely without executing shell syntax from the env file.
trim_whitespace() {
    local s="$1"
    s="${s#"${s%%[![:space:]]*}"}"
    s="${s%"${s##*[![:space:]]}"}"
    printf '%s' "$s"
}

get_env_value() {
    local target_key="$1"
    local line key val found=""
    while IFS= read -r line || [[ -n "$line" ]]; do
        line="${line%$'\r'}"
        [[ -z "$(trim_whitespace "$line")" ]] && continue
        [[ "$(trim_whitespace "$line")" == \#* ]] && continue
        [[ "$line" != *=* ]] && continue
        key="$(trim_whitespace "${line%%=*}")"
        key="${key#export }"
        key="$(trim_whitespace "$key")"
        if [[ "$key" == "$target_key" ]]; then
            val="$(trim_whitespace "${line#*=}")"
            if [[ ${#val} -ge 2 ]]; then
                if [[ "${val:0:1}" == '"' && "${val: -1}" == '"' ]]; then
                    val="${val:1:${#val}-2}"
                elif [[ "${val:0:1}" == "'" && "${val: -1}" == "'" ]]; then
                    val="${val:1:${#val}-2}"
                fi
            fi
            found="$val"
        fi
    done < "${ENV_FILE}"
    printf '%s' "$found"
}

is_placeholder() {
    local lower
    lower="$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]')"
    case "$lower" in
        ""|\
        changeme|changeme*|\
        change_me|change_me*|\
        change-me|change-me*|\
        replace_me|replace_me*|\
        replace-me|replace-me*|\
        placeholder|placeholder*|\
        your_*|your-*|\
        todo|todo*|\
        example|example*|\
        digires_dev|\
        test-secret*|\
        secret|password|\
        "<"*">")
            return 0
            ;;
        *)
            return 1
            ;;
    esac
}

ERRORS=()

require_secret() {
    local var_name="$1"
    local min_len="$2"
    local value
    value="$(get_env_value "$var_name")"
    if [[ -z "$value" ]]; then
        ERRORS+=("${var_name}: missing or empty")
        return
    fi
    if is_placeholder "$value"; then
        ERRORS+=("${var_name}: still set to an insecure placeholder value")
        return
    fi
    if [[ ${#value} -lt ${min_len} ]]; then
        ERRORS+=("${var_name}: must be at least ${min_len} characters (got ${#value})")
        return
    fi
}

require_url_safe_secret() {
    local var_name="$1"
    local min_len="$2"
    local value
    require_secret "$var_name" "$min_len"
    value="$(get_env_value "$var_name")"
    if [[ -n "$value" ]] && [[ "$value" == *[/@:?\#]* ]]; then
        ERRORS+=("${var_name}: must not contain URL delimiter characters (/, @, :, ?, #); generate a URL-safe value with 'openssl rand -hex 24'")
    fi
}

require_nonempty() {
    local var_name="$1"
    local value
    value="$(get_env_value "$var_name")"
    if [[ -z "$value" ]] || is_placeholder "$value"; then
        ERRORS+=("${var_name}: must be set to a concrete lab value")
    fi
}

# Validate every mandatory secret fail-closed.
require_url_safe_secret "POSTGRES_PASSWORD" 12
require_url_safe_secret "REDIS_PASSWORD" 12
require_secret "SECRET_KEY" 32
require_secret "NEXTAUTH_SECRET" 32
require_secret "OAUTH2_PROXY_COOKIE_SECRET" 16
require_secret "OAUTH2_PROXY_CLIENT_ID" 4
require_secret "OAUTH2_PROXY_CLIENT_SECRET" 8
require_secret "EZC_SERVER_SECRET" 32

# Validate core gateway / origin configuration.
require_nonempty "LAB_DOMAIN"
require_nonempty "LAB_PUBLIC_URL"
require_nonempty "CORS_ORIGINS"
require_nonempty "OAUTH2_PROXY_EMAIL_DOMAINS"

EMAIL_DOMAINS_VAL="$(get_env_value "OAUTH2_PROXY_EMAIL_DOMAINS")"
if [[ -n "${EMAIL_DOMAINS_VAL}" ]]; then
    IFS=',' read -r -a _email_domain_items <<< "${EMAIL_DOMAINS_VAL}"
    for _domain_raw in "${_email_domain_items[@]}"; do
        _domain_trimmed="$(trim_whitespace "${_domain_raw}")"
        if [[ "${_domain_trimmed}" == "*" ]]; then
            ERRORS+=("OAUTH2_PROXY_EMAIL_DOMAINS: wildcard '*' is not permitted on a lab server; list allowed institutional domains (e.g. tue.nl)")
            break
        fi
    done
fi

LAB_PUBLIC_URL_VAL="$(get_env_value "LAB_PUBLIC_URL")"
COOKIE_SECURE_VAL="$(get_env_value "OAUTH2_PROXY_COOKIE_SECURE")"
if [[ -n "${LAB_PUBLIC_URL_VAL}" && "${LAB_PUBLIC_URL_VAL}" != https://* && "${COOKIE_SECURE_VAL:-true}" != "false" ]]; then
    ERRORS+=("LAB_PUBLIC_URL: must start with https:// when OAUTH2_PROXY_COOKIE_SECURE is enabled")
fi

if [[ ${#ERRORS[@]} -gt 0 ]]; then
    echo "ERROR: Lab deployment configuration check failed (${ENV_FILE}):" >&2
    for err in "${ERRORS[@]}"; do
        echo "  - ${err}" >&2
    done
    exit 1
fi

COMPOSE_CMD=(docker compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" up -d --build)

if [[ "${CHECK_ONLY}" -eq 1 ]]; then
    echo "OK: Lab deployment configuration validated (${ENV_FILE})."
    echo "Dry-run command: ${COMPOSE_CMD[*]}"
    exit 0
fi

# Verify TLS certificate material before starting nginx so the gateway fails closed cleanly.
TLS_DIR_RAW="$(get_env_value "LAB_TLS_CERT_DIR")"
TLS_DIR="${TLS_DIR_RAW:-${SCRIPT_DIR}/certs}"
if [[ "${TLS_DIR}" != /* ]]; then
    TLS_DIR="${REPO_ROOT}/${TLS_DIR#./}"
fi

if [[ ! -f "${TLS_DIR}/fullchain.pem" || ! -f "${TLS_DIR}/privkey.pem" ]]; then
    echo "ERROR: TLS certificate files not found in ${TLS_DIR}." >&2
    echo "Expected ${TLS_DIR}/fullchain.pem and ${TLS_DIR}/privkey.pem." >&2
    echo "See docs/deployment/lab-server.md for TLS setup instructions." >&2
    exit 1
fi

if ! command -v docker >/dev/null 2>&1; then
    echo "ERROR: docker CLI not found in PATH." >&2
    exit 1
fi

exec "${COMPOSE_CMD[@]}"
