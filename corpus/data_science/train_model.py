"""Train the sales model."""
import os
from features import build_features
from model_utils import save_model

SEED = int(os.getenv("SEED", "42"))

if __name__ == "__main__":
    save_model(build_features())
