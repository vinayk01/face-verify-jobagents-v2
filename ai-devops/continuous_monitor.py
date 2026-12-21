
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from docker_monitor import (
    FRONTEND_CONTAINER,
    BACKEND_CONTAINER,
    DB_CONTAINER,
    check_frontend,
    check_backend,
    check_database,
    collect_container_data,
    classify_component,
    analyze_with_ai,
)

INTERVAL = 30
LOG_FILE = Path("logs/incidents.jsonl")

CONTAINERS = {
    "Frontend": FRONTEND_CONTAINER,
    "Backend": BACKEND_CONTAINER,
    "PostgreSQL": DB_CONTAINER,
}

READINESS_CHECKS = {
    "Frontend": check_frontend,
    "Backend": check_backend,
    "PostgreSQL": check_database,
}

previous_status = {}


def write_event(event):
    """Append one JSON event to the incident history."""
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)

    with LOG_FILE.open("a", encoding="utf-8") as file:
        file.write(json.dumps(event) + "\n")


def monitor_once():
    global previous_status

    timestamp = datetime.now(timezone.utc).isoformat()

    print("\n========================================")
    print("CONTINUOUS AI DEVOPS MONITOR")
    print("Time:", timestamp)
    print("========================================")

    report = []

    for component, container in CONTAINERS.items():
        container_data = collect_container_data(container)
        readiness = READINESS_CHECKS[component]()

        status = classify_component(container_data, readiness)

        item = {
            "component": component,
            "container": container_data,
            "readiness": readiness,
            "health_status": status,
        }

        report.append(item)

        print(
            f"{component}: {status} | "
            f"Container: {container_data['status']} | "
            f"Readiness: {readiness['detail']}"
        )

    current_status = {
        item["component"]: item["health_status"]
        for item in report
    }

    incidents = []

    for component, status in current_status.items():

        old_status = previous_status.get(component)

        # Record a new incident or a changed severity.
        if status in ("WARNING", "CRITICAL") and status != old_status:

            event = {
                "timestamp": timestamp,
                "event": "INCIDENT",
                "component": component,
                "previous_status": old_status,
                "current_status": status,
            }

            write_event(event)
            incidents.append(
                next(
                    item for item in report
                    if item["component"] == component
                )
            )

            print("NEW INCIDENT:", component, status)

        # Record recovery when a previously unhealthy service becomes healthy.
        elif old_status in ("WARNING", "CRITICAL") and status == "HEALTHY":

            event = {
                "timestamp": timestamp,
                "event": "RECOVERY",
                "component": component,
                "previous_status": old_status,
                "current_status": status,
            }

            write_event(event)
            print("RECOVERED:", component)

    previous_status = current_status

    if incidents:
        print("\nSending new incidents to Ollama...")

        try:
            ai_result = analyze_with_ai({
                "timestamp": timestamp,
                "affected_components": incidents,
            })

            print("\nAI INCIDENT ANALYSIS:")
            print(ai_result)

        except Exception as error:
            print("AI analysis failed:", error)

    else:
        print("\nNo new incidents or recoveries detected.")

    print("\nCurrent overall health:")

    if "CRITICAL" in current_status.values():
        print("CRITICAL")
    elif "WARNING" in current_status.values():
        print("WARNING")
    else:
        print("HEALTHY")


def main():
    print("Starting continuous monitoring...")
    print("Monitoring interval:", INTERVAL, "seconds")
    print("Press CTRL+C to stop.")

    try:
        while True:
            start_time = time.monotonic()

            try:
                monitor_once()
            except Exception as error:
                print("Monitoring cycle failed:", error)

            elapsed = time.monotonic() - start_time
            sleep_time = max(0, INTERVAL - elapsed)

            print(f"\nNext check in {sleep_time:.1f} seconds.")
            time.sleep(sleep_time)

    except KeyboardInterrupt:
        print("\nMonitoring stopped by user.")


if __name__ == "__main__":
    main()

