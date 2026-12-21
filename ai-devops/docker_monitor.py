import json
import re
import subprocess
from datetime import datetime

import requests


# ----------------------------
# Configuration
# ----------------------------
OLLAMA_URL = "http://localhost:11434/api/generate"
MODEL = "llama3.2:3b"

FRONTEND_CONTAINER = "face-verification-frontend-1"
BACKEND_CONTAINER = "face-verification-backend-1"
DB_CONTAINER = "face-verification-db-1"

FRONTEND_URL = "http://localhost:3000"

CPU_WARNING = 80.0
MEMORY_WARNING = 85.0


# ----------------------------
# Docker command helper
# ----------------------------
def run_command(command, timeout=15):
    """Run a command and return (return_code, stdout, stderr)."""
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return result.returncode, result.stdout.strip(), result.stderr.strip()
    except subprocess.TimeoutExpired:
        return 124, "", f"Command timed out after {timeout} seconds"
    except OSError as error:
        return 1, "", str(error)


# ----------------------------
# Container metrics
# ----------------------------
def collect_container_data(container):
    inspect_code, inspect_output, inspect_error = run_command(
        ["docker", "inspect", container]
    )

    if inspect_code != 0:
        return {
            "container": container,
            "running": False,
            "status": "unknown",
            "restart_count": None,
            "cpu_percent": None,
            "memory_percent": None,
            "error": inspect_error or inspect_output or "docker inspect failed",
        }

    try:
        inspect_data = json.loads(inspect_output)[0]
        state = inspect_data.get("State", {})
        running = bool(state.get("Running", False))
        status = state.get("Status", "unknown")
        restart_count = inspect_data.get("RestartCount", 0)
    except (ValueError, IndexError, TypeError) as error:
        return {
            "container": container,
            "running": False,
            "status": "unknown",
            "restart_count": None,
            "cpu_percent": None,
            "memory_percent": None,
            "error": f"Could not parse docker inspect output: {error}",
        }

    stats_code, stats_output, stats_error = run_command(
        ["docker", "stats", "--no-stream", "--format", "{{json .}}", container]
    )

    cpu_percent = None
    memory_percent = None
    stats_parse_error = None

    if stats_code == 0 and stats_output:
        try:
            stats = json.loads(stats_output.splitlines()[0])
            cpu_match = re.search(r"[\d.]+", stats.get("CPUPerc", ""))
            memory_match = re.search(r"[\d.]+", stats.get("MemPerc", ""))

            if cpu_match:
                cpu_percent = float(cpu_match.group())
            if memory_match:
                memory_percent = float(memory_match.group())
        except (ValueError, IndexError, TypeError) as error:
            stats_parse_error = f"Could not parse docker stats output: {error}"
    else:
        stats_parse_error = stats_error or stats_output or "docker stats failed"

    return {
        "container": container,
        "running": running,
        "status": status,
        "restart_count": restart_count,
        "cpu_percent": cpu_percent,
        "memory_percent": memory_percent,
        "error": stats_parse_error,
    }


# ----------------------------
# Application readiness checks
# ----------------------------
def check_frontend():
    try:
        response = requests.get(FRONTEND_URL, timeout=5)
        healthy = 200 <= response.status_code < 300
        return {
            "healthy": healthy,
            "detail": f"HTTP {response.status_code}",
        }
    except requests.exceptions.RequestException as error:
        return {
            "healthy": False,
            "detail": f"Frontend request failed: {error}",
        }


def check_backend():
    code, output, error = run_command(
        [
            "docker",
            "exec",
            BACKEND_CONTAINER,
            "python",
            "-c",
            (
                "import urllib.request; "
                "r=urllib.request.urlopen("
                "'http://127.0.0.1:8000/openapi.json', timeout=5); "
                "print(r.status)"
            ),
        ],
        timeout=10,
    )

    healthy = code == 0 and output.strip() == "200"
    detail = "HTTP 200 from FastAPI /openapi.json" if healthy else (
        error or output or "Backend readiness check failed"
    )
    return {"healthy": healthy, "detail": detail}


def check_database():
    code, output, error = run_command(
        [
            "docker",
            "exec",
            DB_CONTAINER,
            "pg_isready",
            "-U",
            "face",
            "-d",
            "face",
        ],
        timeout=10,
    )

    healthy = code == 0
    detail = output if healthy else (error or output or "PostgreSQL readiness check failed")
    return {"healthy": healthy, "detail": detail}


# ----------------------------
# Deterministic health classification
# ----------------------------
def classify_component(container_data, readiness):
    if not container_data["running"] or not readiness["healthy"]:
        return "CRITICAL"

    cpu = container_data["cpu_percent"]
    memory = container_data["memory_percent"]

    # Missing metrics are not treated as healthy: report an observation warning.
    if cpu is None or memory is None:
        return "WARNING"

    if cpu > CPU_WARNING or memory > MEMORY_WARNING:
        return "WARNING"

    return "HEALTHY"


# ----------------------------
# AI incident explanation
# ----------------------------
def analyze_with_ai(incidents):
    prompt = f"""
You are an AI assistant helping a DevOps engineer investigate incidents.

The following information was collected by Python monitoring.
Treat the supplied measurements and health classifications as the evidence.

STRICT RULES:
- Do not change or override Python's health status.
- Do not invent failures, errors, metrics, events, or root causes.
- Do not claim a possible cause is confirmed.
- If evidence is insufficient, explicitly say so.
- Do not investigate components that are not included in the incident data.
- Recommend read-only diagnostic commands only.
- Never recommend destructive commands or configuration changes.
- Never execute remediation.
- Keep the response concise and operational.

Incident data:
{json.dumps(incidents, indent=2)}

Provide:
1. Confirmed incident facts from the supplied data.
2. Possible causes, clearly labelled as possibilities.
3. Safe read-only diagnostic commands.
4. The single best next investigation step.
"""

    response = requests.post(
        OLLAMA_URL,
        json={
            "model": MODEL,
            "prompt": prompt,
            "stream": False,
            "options": {"temperature": 0},
        },
        timeout=180,
    )
    response.raise_for_status()

    response_data = response.json()
    return response_data.get("response", "Ollama returned an empty response.")


# ----------------------------
# Main monitoring workflow
# ----------------------------
def main():
    print("\n===== AI DEVOPS MONITOR V3.1 =====")
    print("Time:", datetime.now().astimezone())

    containers = {
        "Frontend": FRONTEND_CONTAINER,
        "Backend": BACKEND_CONTAINER,
        "PostgreSQL": DB_CONTAINER,
    }

    readiness_checks = {
        "Frontend": check_frontend,
        "Backend": check_backend,
        "PostgreSQL": check_database,
    }

    report = []

    for component, container in containers.items():
        print(f"\nChecking {component}...")

        container_data = collect_container_data(container)
        readiness = readiness_checks[component]()
        severity = classify_component(container_data, readiness)

        item = {
            "component": component,
            "container": container_data,
            "readiness": readiness,
            "health_status": severity,
        }
        report.append(item)

        print("Container status:", container_data["status"])
        print("Running:", container_data["running"])
        print("Restart count:", container_data["restart_count"])
        print("CPU:", container_data["cpu_percent"])
        print("Memory:", container_data["memory_percent"])
        print("Readiness:", readiness["detail"])
        print("Health:", severity)

        if container_data.get("error"):
            print("Metrics/inspection note:", container_data["error"])

    statuses = [item["health_status"] for item in report]

    if "CRITICAL" in statuses:
        overall = "CRITICAL"
    elif "WARNING" in statuses:
        overall = "WARNING"
    else:
        overall = "HEALTHY"

    print("\n===== PYTHON VERIFIED HEALTH SUMMARY =====")
    print("Overall status:", overall)

    for item in report:
        print(f'{item["component"]}: {item["health_status"]}')

    incidents = [
        item
        for item in report
        if item["health_status"] in ("CRITICAL", "WARNING")
    ]

    if not incidents:
        print("\n===== INCIDENT ANALYSIS =====")
        print("No incidents detected.")
        print("All application components are healthy.")
        print("Ollama was not called.")
    else:
        print("\n===== INCIDENT DETECTED =====")
        print("Affected components:", len(incidents))

        for incident in incidents:
            print(incident["component"], "=>", incident["health_status"])

        print("\nSending incident details to Ollama...")

        try:
            result = analyze_with_ai(
                {
                    "overall_status": overall,
                    "affected_components": incidents,
                }
            )
            print("\n===== AI INCIDENT EXPLANATION =====")
            print(result)
            print("\nNOTE: AI analysis is advisory. Python health checks remain authoritative.")
        except requests.exceptions.RequestException as error:
            print("Ollama API error:", error)
        except (ValueError, KeyError) as error:
            print("Could not read Ollama response:", error)

    print("\n===== MONITORING COMPLETED =====")


if __name__ == "__main__":
    main()

