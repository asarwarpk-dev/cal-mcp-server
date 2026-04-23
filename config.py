import os
from dotenv import load_dotenv

load_dotenv()

class Settings:
    CAL_API_KEY: str = os.getenv("CAL_API_KEY")
    CAL_USERNAME: str = os.getenv("CAL_USERNAME")
    CAL_BASE_URL: str = os.getenv("CAL_BASE_URL", "https://api.cal.com/v2")

    @classmethod
    def validate(cls):
        if not cls.CAL_API_KEY:
            raise ValueError("CAL_API_KEY is not set in environment")

settings = Settings()
settings.validate()