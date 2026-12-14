from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    database_url: str = "sqlite:///./dayflow.db"
    secret_key: str = "change-this-secret-before-deploying"
    admin_username: str = "griffit"
    admin_password: str = "change-me-now"
    cors_origins: str = "http://localhost:5173"
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

settings = Settings()
