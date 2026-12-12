from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    APP_NAME: str = "DataForge ETL Platform"
    ENVIRONMENT: str = "development"
    DATABASE_URL: str = "postgresql+psycopg2://postgres:postgres@localhost:5432/dataforge"
    STORAGE_DIR: str = "./storage"
    MAX_UPLOAD_SIZE_MB: int = 100
    CHUNK_SIZE: int = 10000
    LOG_LEVEL: str = "INFO"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def upload_dir(self) -> Path:
        path = Path(self.STORAGE_DIR) / "uploads"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def export_dir(self) -> Path:
        path = Path(self.STORAGE_DIR) / "exports"
        path.mkdir(parents=True, exist_ok=True)
        return path


settings = Settings()