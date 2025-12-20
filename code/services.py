from typing import Optional, List
import numpy as np
from sqlmodel import Session, select
import serial
import time
import pandas as pd
import serial.tools.list_ports
import math
from sqlalchemy import delete

from models import Experiment, Measurement, Absorbance, engine

# Map instrument channel labels to model field names to match the Arduino order
CHANNEL_MAP = {
    "CH_PURPLE_F1_405NM": "channel_1",
    "CH_DARK_BLUE_F2_425NM": "channel_2",
    "CH_BLUE_FZ_450NM": "channel_3",
    "CH_LIGHT_BLUE_F3_475NM": "channel_4",
    "CH_BLUE_F4_515NM": "channel_5",
    "CH_GREEN_F5_550NM": "channel_6",
    "CH_GREEN_FY_555NM": "channel_7",
    "CH_ORANGE_FXL_600NM": "channel_8",
    "CH_BROWN_F6_640NM": "channel_9",
    "CH_RED_F7_690NM": "channel_10",
    "CH_DARK_RED_F8_745NM": "channel_11",
    "CH_VIS_1": "channel_12",
    "CH_NIR_855NM": "channel_13",
}

def connect_instrument():
    def find_arduino():
        """Automatically locate the Arduino."""
        for port in serial.tools.list_ports.comports():
            desc = port.description.lower()
            dev = port.device.lower()
            if (
                'arduino' in desc
                or 'usbmodem' in desc
                or 'ch340' in desc
                or 'usbmodem' in dev
            ):
                return port.device
        return None
    port = find_arduino()
    if port:
        print(f"Found Arduino on {port}")
        arduino = serial.Serial(port, 115200, timeout=2)
        return arduino

    else:
        print("Arduino not found")

def read_instrument(command: str = "READ"):
    """Read replicates from the instrument; ensure each replicate uses a fresh serial read."""
    serial_cmd = connect_instrument()
    if serial_cmd is None:
        raise RuntimeError("Instrument not found")

    time.sleep(0.5)  # allow a reset
    serial_cmd.reset_input_buffer()
    serial_cmd.reset_output_buffer()

    channels = list(CHANNEL_MAP.keys())
    rows: list[list[int]] = []

    for _ in range(3):
        serial_cmd.write(f"{command}\n".encode())
        line = serial_cmd.readline().decode().strip()
        print("Got:", line)
        if not line:
            continue
        parts = line.split(",")
        try:
            values = list(map(int, parts))
        except ValueError:
            continue
        if len(values) != len(channels):
            continue
        rows.append(values)
        time.sleep(0.15)  # brief delay between replicates

    serial_cmd.close()
    if not rows:
        raise RuntimeError("No readings captured from instrument")

    return pd.DataFrame(rows, columns=channels)


def _channel_values_from_series(series: pd.Series) -> dict[str, float]:
    return {dst: float(series.get(src, 0.0)) for src, dst in CHANNEL_MAP.items()}  # convert a pandas row to a dictionary mapping


def save_experiment(
    experiment_name: str,
    operator: str,
    blank_name: str,
    dark_df: pd.DataFrame,
    blank_df: pd.DataFrame,
) -> int:

    experiment = Experiment(
        experiment_name=experiment_name,
        operator=operator,
        blank_name=blank_name,
    )

    with Session(engine) as session:
        session.add(experiment)
        session.commit()
        session.refresh(experiment)
        experiment_id = experiment.id

        _save_calibration_replicates(session, experiment_id, "dark", dark_df)
        _save_calibration_replicates(session, experiment_id, "blank", blank_df)
        session.commit()

    return experiment_id


def save_sample_measurements(
    experiment_id: int,
    sample_name: str,
    df: pd.DataFrame,
) -> None:
    with Session(engine) as session:
        for idx, row in df.reset_index(drop=True).iterrows():
            channels = _channel_values_from_series(row)
            measurement = Measurement(
                experiment_id=experiment_id,
                sample_name=sample_name,
                measurement_type="sample",
                replicate=idx + 1,
                photodiode=float(row.get("PHOTODIODE", 0.0)),
                **channels,
            )
            session.add(measurement)
        session.commit()
    # Compute and persist absorbance rows so the results page has data ready
    get_absorbance(experiment_id)


def _save_calibration_replicates(
    session: Session,
    experiment_id: int,
    measurement_type: str,
    df: pd.DataFrame,
) -> None:
    """Persist dark/blank triplicates as raw measurements."""
    for idx, row in df.reset_index(drop=True).iterrows():
        channels = _channel_values_from_series(row)
        session.add(
            Measurement(
                experiment_id=experiment_id,
                sample_name=measurement_type,
                measurement_type=measurement_type,
                replicate=idx + 1,
                photodiode=float(row.get("PHOTODIODE", 0.0)),
                **channels,
            )
        )

def get_absorbance(experiment_id: int) -> pd.DataFrame:
    """Compute absorbance for an experiment and persist to Absorbance table."""
    statement = (
        select(Measurement)
        .where(Measurement.experiment_id == experiment_id)
        .order_by(Measurement.measurement_type, Measurement.sample_name, Measurement.replicate)
    )

    rows = []
    with Session(engine) as session:
        for m in session.exec(statement):
            for i in range(1, 14):
                rows.append(
                    {
                        "experiment_id": m.experiment_id,
                        "measurement_type": m.measurement_type,
                        "sample_name": m.sample_name,
                        "replicate": m.replicate,
                        "channel": f"channel_{i}",
                        "value": getattr(m, f"channel_{i}"),
                    }
                )
    df = pd.DataFrame(rows)
    if df.empty:
        return df

    for col in ["sample_name", "measurement_type", "channel"]:
        df[col] = df[col].astype(str)

    df["value"] = pd.to_numeric(df["value"], errors="coerce")

    avg_df = (
        df.groupby(["experiment_id", "sample_name", "measurement_type", "channel"])["value"]
        .mean()
        .reset_index()
    )

    sample_avg = avg_df[avg_df["measurement_type"] == "sample"].rename(columns={"value": "sample"})

    dark_avg = (
        avg_df[avg_df["measurement_type"] == "dark"][["experiment_id", "channel", "value"]].rename(
            columns={"value": "dark"}
        )
    )

    blank_avg = (
        avg_df[avg_df["measurement_type"] == "blank"][["experiment_id", "channel", "value"]].rename(
            columns={"value": "blank"}
        )
    )

    merged = (
        sample_avg.merge(dark_avg, on=["experiment_id", "channel"], how="left").merge(
            blank_avg, on=["experiment_id", "channel"], how="left"
        )
    )

    EPS = 1e-12

    # Calculate absorbance using dark-corrected intensities and guard against divide-by-zero
    merged["sample_corrected"] = merged["sample"] - merged["dark"]
    merged["blank_corrected"] = merged["blank"] - merged["dark"]
    ratio = (merged["sample_corrected"].clip(lower=EPS)) / (merged["blank_corrected"].clip(lower=EPS))
    merged["abs"] = -np.log10(ratio)

    merged["absorbance_low_warning"] = (
        (merged["sample_corrected"] < EPS) | (merged["blank_corrected"] < EPS)
    )

    merged_concise = merged[["experiment_id", "sample_name", "channel", "abs"]]

    absorbance_df = (
        merged_concise.pivot(index=["experiment_id", "sample_name"], columns="channel", values="abs")
        .reset_index()
    )

    absorbance_df = absorbance_df.rename(columns=lambda c: c.replace("channel_", "channel_"))
    absorbance_df = absorbance_df.fillna(0.0)

    with Session(engine) as session:
        session.exec(delete(Absorbance).where(Absorbance.experiment_id == experiment_id))
        session.commit()

        for _, row in absorbance_df.iterrows():
            record = Absorbance(
                experiment_id=row["experiment_id"],
                sample_name=row["sample_name"],
                replicate=1,  # or adjust if needed
                channel_1=row.get("channel_1"),
                channel_2=row.get("channel_2"),
                channel_3=row.get("channel_3"),
                channel_4=row.get("channel_4"),
                channel_5=row.get("channel_5"),
                channel_6=row.get("channel_6"),
                channel_7=row.get("channel_7"),
                channel_8=row.get("channel_8"),
                channel_9=row.get("channel_9"),
                channel_10=row.get("channel_10"),
                channel_11=row.get("channel_11"),
                channel_12=row.get("channel_12"),
                channel_13=row.get("channel_13"),
                # If you add channel_14 later, do the same here
            )
            session.add(record)
        session.commit()

    return absorbance_df


def get_experiments() -> List[Experiment]:
    """Return all experiments."""
    with Session(engine) as session:
        return session.exec(select(Experiment)).all()


def get_samples_for_experiment(experiment_id: int) -> List[dict]:
    """Return sample summaries for a given experiment."""
    with Session(engine) as session:
        measurements = session.exec(
            select(Measurement).where(
                Measurement.experiment_id == experiment_id,
                Measurement.measurement_type == "sample",
            )
        ).all()

    samples = {}
    for m in measurements:
        entry = samples.setdefault(m.sample_name, {"sample_name": m.sample_name, "replicates": set()})
        entry["replicates"].add(m.replicate)

    # convert replicate sets to counts
    return [
        {
            "sample_name": name,
            "replicates": len(data["replicates"]),
        }
        for name, data in samples.items()
    ]


def get_average_measurement(experiment_id: int, measurement_type: str) -> dict[str, float]:
    """Return average channel values for a given measurement type (e.g. blank or dark)."""
    with Session(engine) as session:
        measurements = session.exec(
            select(Measurement).where(
                Measurement.experiment_id == experiment_id,
                Measurement.measurement_type == measurement_type,
            )
        ).all()

    if not measurements:
        return {}

    sums = {ch: 0.0 for ch in CHANNEL_MAP.values()}
    count = 0
    for m in measurements:
        count += 1
        for ch in CHANNEL_MAP.values():
            sums[ch] += float(getattr(m, ch, 0.0))

    return {ch: (sums[ch] / count if count else 0.0) for ch in CHANNEL_MAP.values()}


def get_absorbance_records(experiment_id: int) -> List[dict]:
    """Return stored Absorbance rows with instrument channel labels."""
    reverse_map = {v: k for k, v in CHANNEL_MAP.items()}  # channel_1 -> CH_PURPLE_F1_405NM
    with Session(engine) as session:
        rows = session.exec(
            select(Absorbance).where(Absorbance.experiment_id == experiment_id)
        ).all()

    # If nothing stored yet, compute from measurements and fetch again.
    if not rows:
        get_absorbance(experiment_id)
        with Session(engine) as session:
            rows = session.exec(
                select(Absorbance).where(Absorbance.experiment_id == experiment_id)
            ).all()

    result: List[dict] = []
    for r in rows:
        data = r.dict()
        for ch_field, inst_label in reverse_map.items():
            if ch_field in data:
                data[inst_label] = data.pop(ch_field)
        result.append(data)
    return result
