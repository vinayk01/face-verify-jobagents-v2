from fastapi.staticfiles import StaticFiles
import subprocess
from fastapi.responses import FileResponse
import json
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException

from docker_monitor import (
    FRONTEND_CONTAINER,
    BACKEND_CONTAINER,
    DB_CONTAINER,
    check_frontend,
    check_backend,
    check_database,
    collect_container_data,
    classify_component,
)

app = FastAPI(
    title="AI DevOps Monitoring API",
    description="Docker health monitoring and incident history",
    version="1.0.0",
)
# Serve dashboard static files
app.mount(
    "/static",
    StaticFiles(directory=Path(__file__).parent / "static"),
    name="static"
)

# Dashboard homepage
@app.get("/")
def dashboard():
    return FileResponse(Path(__file__).parent / "static" / "index.html")

LOG_FILE = Path(__file__).parent / "logs" / "incidents.jsonl"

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


@app.get("/health")
def health():
    return {
        "api": "healthy",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/status")
def get_status():
    report = []

    for component, container in CONTAINERS.items():
        try:
            container_data = collect_container_data(container)
            readiness = READINESS_CHECKS[component]()
            status = classify_component(container_data, readiness)

            report.append({
                "component": component,
                "health_status": status,
                "container": container_data,
                "readiness": readiness,
            })

        except Exception as error:
            report.append({
                "component": component,
                "health_status": "CRITICAL",
                "container": {
                    "container": container,
                    "error": str(error),
                },
                "readiness": {
                    "healthy": False,
                    "detail": "Health check failed",
                },
            })

    statuses = [item["health_status"] for item in report]

    if "CRITICAL" in statuses:
        overall = "CRITICAL"
    elif "WARNING" in statuses:
        overall = "WARNING"
    else:
        overall = "HEALTHY"

    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "overall_status": overall,
        "components": report,
    }

@app.get("/logs/{component}")
def get_container_logs(component: str):

    container_mapping = {
        "Frontend": FRONTEND_CONTAINER,
        "Backend": BACKEND_CONTAINER,
        "PostgreSQL": DB_CONTAINER,
    }

    if component not in container_mapping:
        raise HTTPException(
            status_code=404,
            detail="Unknown component"
        )

    container = container_mapping[component]

    try:
        result = subprocess.run(
            ["docker", "logs", "--tail", "100", container],
            capture_output=True,
            text=True,
            timeout=10
        )

        logs = result.stdout + result.stderr

        if result.returncode != 0:
            raise HTTPException(
                status_code=500,
                detail=logs or "Unable to retrieve container logs"
            )

        return {
            "component": component,
            "container": container,
            "lines": 100,
            "logs": logs
        }

    except subprocess.TimeoutExpired:
        raise HTTPException(
            status_code=504,
            detail="Docker log request timed out"
        )

@app.get("/incidents")
def get_incidents():
    if not LOG_FILE.exists():
        return {
            "total": 0,
            "incidents": [],
        }

    incidents = []

    try:
        with LOG_FILE.open("r", encoding="utf-8") as file:
            for line_number, line in enumerate(file, start=1):
                if not line.strip():
                    continue

                try:
                    incidents.append(json.loads(line))
                except json.JSONDecodeError:
                    raise HTTPException(
                        status_code=500,
                        detail=f"Invalid JSON in incident log at line {line_number}",
                    )

    except OSError as error:
        raise HTTPException(
            status_code=500,
            detail=f"Could not read incident history: {error}",
        )

    return {
        "total": len(incidents),
        "incidents": incidents,
    }

