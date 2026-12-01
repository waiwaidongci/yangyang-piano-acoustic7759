"""Input contract for 钢琴整音频带压缩."""
from pydantic import BaseModel, ConfigDict, Field


SLUG = 'yangyang-piano-acoustic'
TITLE = '钢琴整音频带压缩'
METHOD = '主成分分析 PCA'
TEAM = '木阶音乐厅整音室'
WORKFLOW = '汇总不同琴槌触键下五个频带能量，给外场探头降低回传的维度。'
DOWNSTREAM = '交付解释方差、频带载荷和需要复测的高重构残差触键。'
RESOURCE = 'hammer-sweeps'
SAMPLE_FILE = 'grand-piano-a15.csv'
MIN_ROWS = 35


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, strict=True)
    id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    band_125: float = Field(ge=0, le=100)
    band_250: float = Field(ge=0, le=100)
    band_500: float = Field(ge=0, le=100)
    band_1000: float = Field(ge=0, le=100)
    band_2000: float = Field(ge=0, le=100)


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    components: int = Field(2, ge=1, le=5)


def normalize(rows):
    identifiers = {row["id"] for row in rows}
    if len(identifiers) != len(rows):
        raise ValueError("Observation IDs must be unique within a batch.")
    return rows
