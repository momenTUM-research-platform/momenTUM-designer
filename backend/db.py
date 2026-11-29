# db.py
import logging
from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase
from config import settings

logger = logging.getLogger(__name__)

_client: AsyncIOMotorClient | None = None
_db: AsyncIOMotorDatabase | None = None


async def get_db() -> AsyncIOMotorDatabase:
    """
    FastAPI dependency that returns the shared Motor database.

    The Mongo client is created lazily inside the running FastAPI event loop,
    instead of at import time. This avoids "Future attached to a different loop"
    errors while preserving the same database functionality.
    """
    global _client, _db

    if _client is None or _db is None:
        logger.info(
            "Creating MongoDB client for database %s at %s",
            settings.mongo_db,
            settings.mongo_url,
        )
        _client = AsyncIOMotorClient(settings.mongo_url)
        _db = _client[settings.mongo_db]

        try:
            await _client.admin.command("ping")
            logger.info("Connected to MongoDB database %s", settings.mongo_db)
        except Exception:
            logger.exception("Failed to connect to MongoDB")
            raise

    return _db