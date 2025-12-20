from datetime import datetime
from sqlmodel import SQLModel, Field, create_engine
from pathlib import Path


# Always keep the database alongside this file
BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "spectro.db"
sqlite_url = f"sqlite:///{DB_PATH}"

engine = create_engine(sqlite_url, echo=False)

class Experiment(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    date: datetime = Field(default_factory=datetime.utcnow)
    experiment_name: str = Field(index=True, max_length=50)
    operator: str
    blank_name: str

class Measurement(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    timestamp: datetime = Field(default_factory=datetime.utcnow)
    experiment_id: int = Field(foreign_key="experiment.id")
    sample_name: str = Field(index=True, max_length=50)
    measurement_type: str = Field(default="sample", index=True)  # sample, dark, blank
    replicate: int = 1
    channel_1: float
    channel_2: float
    channel_3: float
    channel_4: float
    channel_5: float
    channel_6: float
    channel_7: float
    channel_8: float
    channel_9: float
    channel_10: float
    channel_11: float
    channel_12: float
    channel_13: float
    photodiode: float = 0.0
    
    
class Absorbance(SQLModel, table = True):
    id: int | None = Field(default=None, primary_key=True)
    timestamp: datetime = Field(default_factory=datetime.utcnow)
    experiment_id: int = Field(foreign_key="experiment.id")
    sample_name: str = Field(index=True, max_length=50)
    replicate: int = 1
    channel_1: float
    channel_2: float
    channel_3: float
    channel_4: float
    channel_5: float
    channel_6: float
    channel_7: float
    channel_8: float
    channel_9: float
    channel_10: float
    channel_11: float
    channel_12: float
    channel_13: float
    photodiode: float = 0.0
def create_db():
    SQLModel.metadata.create_all(engine)
