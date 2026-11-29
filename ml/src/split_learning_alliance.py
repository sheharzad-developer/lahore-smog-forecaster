import pandas as pd

INPUT_PATH = "ml/data/processed/learning_alliance_pm25_features.csv"
OUTPUT_DIR = "ml/data/processed"
FORECAST_GAP_HOURS = 72


def split_data():
    df = pd.read_csv(INPUT_PATH)
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    df = df.sort_values("timestamp").reset_index(drop=True)

    start = df["timestamp"].min()
    end = df["timestamp"].max()
    duration = end - start

    train_boundary = start + duration * 0.70
    validation_boundary = start + duration * 0.85
    gap = pd.Timedelta(hours=FORECAST_GAP_HOURS)

    train = df[df["timestamp"] <= train_boundary - gap].copy()
    validation = df[
        (df["timestamp"] >= train_boundary + gap)
        & (df["timestamp"] <= validation_boundary - gap)
    ].copy()
    test = df[df["timestamp"] >= validation_boundary + gap].copy()

    for name, split in [
        ("train", train),
        ("validation", validation),
        ("test", test),
    ]:
        output_path = f"{OUTPUT_DIR}/learning_alliance_{name}.csv"
        split.to_csv(output_path, index=False)
        print(f"{name}: {len(split)} records -> {output_path}")
        if not split.empty:
            print(split["timestamp"].min(), "to", split["timestamp"].max())


if __name__ == "__main__":
    split_data()
