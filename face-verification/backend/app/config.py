from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg2://face:face@localhost:5432/face"
    jwt_secret: str
    template_key: str  # Fernet key used to encrypt face templates

    # --- face pipeline thresholds ---
    match_threshold: float = 0.40   # cosine similarity, buffalo_l
    min_det_score: float = 0.60
    min_face_px: int = 112
    min_blur_var: float = 0.0       # Laplacian variance; 0 disables the blur check (try 20-40 once it works)
    min_yaw_delta: float = 0.18     # required nose shift (fraction of eye distance)
    max_neutral_yaw: float = 0.20   # first frame must be roughly frontal
    max_image_bytes: int = 5_000_000

    # --- abuse protection ---
    challenge_ttl_seconds: int = 120
    max_failed_attempts: int = 5          # face verify + password login
    max_failed_face_logins: int = 10      # one-shot face login (it scans every few seconds)
    lockout_minutes: int = 10
    face_token_ttl_seconds: int = 3600    # how long a face check unlocks the app

    # --- access ---
    # The first account can always register. After that, registration stays
    # closed unless you set ALLOW_REGISTRATION=true.
    allow_registration: bool = False
    # One-frame face login (no head-turn challenge). It is convenient but a
    # printed photo / phone screen can fool it. Set false to force
    # password + head-turn verification instead.
    face_login_enabled: bool = True

    # --- LLM (Ollama) ---
    ollama_url: str = "http://172.20.215.61:11434"
    ollama_model: str = "llama3.2:3b"     # resume tailoring + cover letters
    ollama_chat_model: str = ""           # dashboard assistant; empty = ollama_model
    ollama_timeout_seconds: int = 180

    # --- job agent ---
    job_agent_enabled: bool = True
    job_refresh_hours: int = 6
    job_refresh_on_start: bool = True
    job_retention_days: int = 45


    # --- Knowledge Base / RAG ---
    ollama_embedding_model: str = "nomic-embed-text"
    embedding_dimensions: int = 768
    knowledge_max_file_bytes: int = 10_000_000
    knowledge_chunk_size: int = 1200
    knowledge_chunk_overlap: int = 200


settings = Settings()
