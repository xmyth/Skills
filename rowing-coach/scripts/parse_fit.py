#!/usr/bin/env python3
"""
FIT File Parser for Rowing Coach Skill

This script extracts key metrics from a FIT file suitable for rowing analysis.
It requires the 'fitparse' library.

Usage:
    python3 scripts/parse_fit.py <path_to_fit_file>
"""

import argparse
import sys
import json
import datetime
import os
import io
import re


try:
    import fitparse
except ImportError:
    print("Error: 'fitparse' library is required. Please install it using: pip install fitparse")
    sys.exit(1)

try:
    import matplotlib.pyplot as plt
    import pandas as pd
    import numpy as np
    MATPLOTLIB_AVAILABLE = True
except ImportError:
    MATPLOTLIB_AVAILABLE = False

# Optional geopy for location
try:
    from geopy.geocoders import Nominatim
    GEOPY_AVAILABLE = True
except ImportError:
    GEOPY_AVAILABLE = False

try:
    from PIL import Image, ImageDraw, ImageFont
    from pilmoji import Pilmoji
    PIL_AVAILABLE = True
    # pilmoji fetches emoji from emojicdn.elk.sh by default, which is unreliable;
    # prefer jsDelivr with a local cache so image rendering does not fail offline.
    try:
        import emoji_source
        emoji_source.install()
    except Exception:
        pass
except ImportError:
    PIL_AVAILABLE = False

# ============== HR CONFIGURATION ==============
# Configure these values for accurate HRR-based training zone classification
# HRR% = (Current HR - Resting HR) / (Max HR - Resting HR) * 100
MAX_HR = 195      # Maximum heart rate
RESTING_HR = 60   # Resting heart rate
# ==============================================

def calculate_hrr_percent(hr, max_hr=MAX_HR, resting_hr=RESTING_HR):
    """Calculate Heart Rate Reserve percentage."""
    if hr <= 0 or max_hr <= resting_hr:
        return 0
    hr_reserve = max_hr - resting_hr
    hrr_percent = ((hr - resting_hr) / hr_reserve) * 100
    return max(0, min(100, hrr_percent))  # Clamp to 0-100

def classify_training_zone(hr, spm=0, max_hr=MAX_HR, resting_hr=RESTING_HR):
    """
    Classify training zone based on HRR%, with SPM as secondary consideration.
    
    Training Zones (based on HRR%):
    - REST: Rest interval (detected from FIT file)
    - UT2: <65% HRR - Low aerobic / steady state
    - UT1: 65-75% HRR - Aerobic development
    - AT:  75-85% HRR - Anaerobic threshold
    - TR:  85-95% HRR - Transport / Race pace
    - AN:  >95% HRR - Anaerobic / Max effort
    """
    if hr <= 0:
        # Fallback to SPM-based classification if no HR data
        if spm <= 0:
            return ""
        elif spm <= 20:
            return "UT2"
        elif spm <= 24:
            return "UT1"
        elif spm <= 28:
            return "AT"
        else:
            return "TR"
    
    hrr = calculate_hrr_percent(hr, max_hr, resting_hr)
    
    if hrr < 65:
        return "UT2"
    elif hrr < 75:
        return "UT1"
    elif hrr < 85:
        return "AT"
    elif hrr < 95:
        return "TR"
    else:
        return "AN"

def get_location_name(lat_semicircles, lon_semicircles):
    """
    Reverse geocode semicircles to a City/Area name.
    """
    if not GEOPY_AVAILABLE:
        return None
        
    try:
        lat = semi_circles_to_degrees(lat_semicircles)
        lon = semi_circles_to_degrees(lon_semicircles)
        
        geolocator = Nominatim(user_agent="rowing_coach_skill_v1")
        # Zoom 10 is typically city level
        location = geolocator.reverse(f"{lat}, {lon}", zoom=10, language="en", timeout=10)
        
        if location:
            addr = location.raw.get("address", {})
            # Try to construct a compact name: City, District
            city = addr.get("city") or addr.get("county") or addr.get("state")
            district = addr.get("suburb") or addr.get("district")
            
            if city and district:
                return f"{city} · {district}"
            return city or location.address
            
    except Exception as e:
        # Catch explicit network errors (URLError) and general exceptions
        # to ensure the script never crashes due to partial internet failure.
        print(f"Warning: Geocoding failed (non-fatal): {e}", file=sys.stderr)
        return None
    except:
        # Catch-all for non-Exception errors (SystemExit, etc - though unlikely here)
        return None
    
    return None

def semi_circles_to_degrees(semi_circles):
    if semi_circles is None:
        return None
    return semi_circles * (180.0 / 2**31)

def parse_fit(file_path):
    try:
        fitfile = fitparse.FitFile(file_path)
    except Exception as e:
        print(f"Error parsing FIT file: {e}")
        return None

    data = {
        "session": {},
        "records": [],
        "laps": []
    }

    # Parse Session
    for record in fitfile.get_messages("session"):
        session_data = {}
        for data_point in record:
            if data_point.name in [
                "total_timer_time", "total_elapsed_time", "total_distance", "total_calories",
                "avg_speed", "max_speed", "avg_heart_rate", "max_heart_rate",
                "avg_cadence", "max_cadence", "total_strokes", "sport", "sub_sport",
                "start_time", "avg_power", "max_power", "total_ascent", "total_descent",
                "start_position_lat", "start_position_long"
            ]:
                value = data_point.value
                if isinstance(value, datetime.datetime):
                    value = value.isoformat()
                session_data[data_point.name] = value
        data["session"] = session_data

    # Parse Records (samples)
    records = []
    for record in fitfile.get_messages("record"):
        record_data = {}
        for data_point in record:
            if data_point.name in [
                "timestamp", "heart_rate", "cadence", "distance", "speed", "power",
                "position_lat", "position_long"
            ]:
                value = data_point.value
                if isinstance(value, datetime.datetime):
                    value = value.isoformat()
                record_data[data_point.name] = value
        if record_data:
            records.append(record_data)
            
    # Simple sampling to avoid huge JSONs output if needed, but we need full data for calc
    # We will keep full records in memory but maybe not print all of them if too large? 
    # For now, let's keep them all for accurate calculation.
    data["records"] = records

    # Parse Laps (Intervals)
    laps = []
    for record in fitfile.get_messages("lap"):
        lap_data = {}
        for data_point in record:
            if data_point.name in [
                "start_time", "total_elapsed_time", "total_timer_time", 
                "total_distance", "avg_speed", "max_speed", "avg_cadence", 
                "max_cadence", "avg_power", "max_power", "avg_heart_rate", 
                "max_heart_rate", "total_calories", "total_strokes", "intensity"
            ]:
                value = data_point.value
                if isinstance(value, datetime.datetime):
                    value = value.isoformat()
                lap_data[data_point.name] = value
        if lap_data:
            laps.append(lap_data)
            
    data["laps"] = laps

    return data

def _trim_session(data, seconds=None, start_seconds=None):
    """Keep only the [start_seconds, seconds] window measured from the first record.

    Two real cases this handles on NK exports:
      - the device kept recording after the finish (paddling back), inflating
        distance and dragging the average pace down;
      - recording started before the race (crew holding at the start line),
        adding idle time to the elapsed figure.

    Laps are clipped at both boundaries, and a clipped lap's distance comes from
    the record distance channel rather than being scaled by time: the dead time
    around a race is a slow drift, so distance is far from linear in time
    (time-scaling once cut a 13.3km session to 10.8km).
    """
    recs = data.get("records") or []
    start_sec = float(start_seconds or 0)
    end_sec = float(seconds) if seconds else None
    if not recs or (start_sec <= 0 and end_sec is None):
        return data

    def _ts(r):
        v = r.get("timestamp") or r.get("dt")
        if isinstance(v, str):
            return datetime.datetime.fromisoformat(v)
        return v

    t0 = _ts(recs[0])
    rel = []
    kept = []
    for r in recs:
        t = _ts(r)
        if t is None or t0 is None:
            kept.append(r)
            continue
        secs = (t - t0).total_seconds()
        rel.append((secs, r))
        if secs >= start_sec and (end_sec is None or secs <= end_sec):
            kept.append(r)
    data["records"] = kept

    def _dist_at(limit):
        """Cumulative distance (from the distance channel) at `limit` seconds."""
        d0 = None
        last = None
        for secs, r in rel:
            if secs > limit:
                break
            dv = r.get("distance")
            if dv is None:
                continue
            dv = float(dv)
            if d0 is None:
                d0 = dv
            last = dv
        if d0 is None or last is None:
            return None
        return last - d0

    laps = data.get("laps") or []
    out_laps = []
    cum = 0.0
    for l in laps:
        t = float(l.get("total_timer_time", 0) or 0)
        lap_start, lap_end = cum, cum + t
        cum = lap_end
        lo = max(lap_start, start_sec)
        hi = lap_end if end_sec is None else min(lap_end, end_sec)
        if hi <= lo + 1e-9:
            if lap_start >= (end_sec if end_sec is not None else float("inf")):
                break
            continue

        if lo <= lap_start + 1e-9 and hi >= lap_end - 1e-9:
            out_laps.append(l)
            continue

        clipped = dict(l)
        clipped["total_timer_time"] = hi - lo
        clipped["total_elapsed_time"] = min(
            float(l.get("total_elapsed_time", hi - lo) or (hi - lo)), hi - lo)
        d_hi, d_lo = _dist_at(hi), _dist_at(lo)
        if d_hi is not None and d_lo is not None and d_hi >= d_lo:
            clipped["total_distance"] = d_hi - d_lo
        else:  # no distance channel: fall back to linear scaling
            frac = (hi - lo) / t if t else 0
            clipped["total_distance"] = float(l.get("total_distance", 0) or 0) * frac
        clipped.pop("avg_speed", None)  # recomputed from the clipped values
        out_laps.append(clipped)

    if out_laps:
        data["laps"] = out_laps

    session = data.get("session") or {}
    if start_sec > 0 and session.get("start_time"):
        # the session now begins at the trim point, so move the clock forward
        try:
            st = session["start_time"]
            if isinstance(st, str):
                st = datetime.datetime.fromisoformat(st)
            session["start_time"] = (st + datetime.timedelta(seconds=start_sec)).isoformat()
        except (ValueError, TypeError):
            pass
    total_d = sum(float(l.get("total_distance", 0) or 0) for l in out_laps)
    total_t = sum(float(l.get("total_timer_time", 0) or 0) for l in out_laps)
    if out_laps:
        session["total_distance"] = total_d
        session["total_timer_time"] = total_t
        session["total_elapsed_time"] = total_t
        session["avg_speed"] = total_d / total_t if total_t > 0 else 0
    return data


def _start_time_from_filename(path):
    """Local start time encoded in an NK export filename, or None.

    NK names exports with the local clock time, e.g.
    "SpdCoach 2763073 20261031 0207PM.fit" -> 2026-10-31 14:07. The device
    writes record times in UTC without an offset, so this is the only reliable
    source of local time for afternoon sessions.
    """
    m = re.search(r"(\d{8}) (\d{4})(AM|PM)\.fit$", os.path.basename(path or ""))
    if not m:
        return None
    date_s, time_s, ampm = m.groups()
    hour, minute = int(time_s[:2]), int(time_s[2:])
    if ampm == "PM" and hour != 12:
        hour += 12
    elif ampm == "AM" and hour == 12:
        hour = 0
    try:
        return datetime.datetime.strptime(date_s, "%Y%m%d").replace(hour=hour, minute=minute)
    except ValueError:
        return None


def calculate_split(speed_m_s):
    """Helper to convert speed (m/s) to 500m split string."""
    if not speed_m_s or speed_m_s <= 0:
        return "-"
    
    split_seconds = 500 / speed_m_s
    # Round to tenths (not truncate) so this agrees with aggregated_metrics,
    # which stores round(pace, 1). Truncation made 209.15 render as 3:29.1
    # while the JSON said 209.2. Carrying tenths == 10 into the next second
    # keeps 119.97 from displaying as "1:59.10".
    total_tenths = int(round(split_seconds * 10))
    minutes, rem = divmod(total_tenths, 600)
    seconds, tenth = divmod(rem, 10)
    return f"{minutes}:{seconds:02}.{tenth}"

def work_aggregate(laps):
    """Distance/time-weighted aggregate over non-rest laps.

    Returns (work_distance_m, work_time_s, avg_speed_m_s). Pace must be derived
    as 500/avg_speed: averaging per-segment speeds (or per-segment paces) gives
    every lap equal weight, which lets a single short sprint outweigh a long
    steady piece. Weighting by time keeps the result equal to total work
    distance divided by total work time.
    """
    work = []
    for l in laps or []:
        if l.get("type") == "Rest":
            continue
        t = float(l.get("total_timer_time", 0) or 0)
        d = float(l.get("total_distance", 0) or 0)
        if t > 0 and d > 0:
            work.append((d, t))
    if not work:
        return 0.0, 0.0, 0.0
    dist = sum(d for d, _ in work)
    time = sum(t for _, t in work)
    speed = dist / time if time > 0 else 0.0
    return dist, time, speed


def work_dps(laps):
    """Distance per stroke across work laps: total distance / total strokes.

    Strokes are the time-integral of rating (SPM * minutes). Averaging each lap's
    DPS unweighted lets a brief high-rate surge outweigh a long steady piece,
    the same bias that affected pace. Rest laps never count: they carry distance
    from drift but no strokes.
    """
    dist = 0.0
    strokes = 0.0
    for l in laps or []:
        if l.get("type") == "Rest":
            continue
        spm = float(l.get("avg_cadence", 0) or 0)
        t = float(l.get("total_timer_time", 0) or 0)
        d = float(l.get("total_distance", 0) or 0)
        if spm > 0 and t > 0 and d > 0:
            dist += d
            strokes += spm * t / 60.0
    return dist / strokes if strokes > 0 else 0.0


def _fmt_dur_min(minutes):
    """Format a duration given in minutes as m:ss (or h:mm:ss)."""
    try:
        total = int(round(float(minutes) * 60))
    except (TypeError, ValueError):
        return "-"
    h, rem = divmod(total, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def _hms_to_sec(txt):
    """Parse '58:45.54' / '1:02:03' into seconds (0.0 on failure)."""
    try:
        parts = [float(x) for x in str(txt).replace(",", ".").split(":")]
    except (TypeError, ValueError):
        return 0.0
    sec = 0.0
    for x in parts:
        sec = sec * 60 + x
    return sec


def _align_to_official(data, official_time):
    """Place the race boundaries from the trajectory, then split segments at them.

    Rather than scaling every segment by one factor, this locates the race on the
    actual path: the window is [0, official] seconds from the first record, and
    each interior boundary is the moment the boat passed that cumulative distance.
    Wall-clock gaps between samples (the device dropped 7s + 9s during the turn on
    the 11-01 race) therefore land in the segment where they happened instead of
    being smeared evenly, and the segment times add up to the official result
    because consecutive segments share their boundaries.
    """
    total_official = _hms_to_sec(official_time)
    laps = data.get("laps") or []
    if total_official <= 0 or not laps:
        return data

    # (seconds, cumulative distance) from the record stream
    pts = []
    t0 = None
    for r in (data.get("processed_records") or []):
        ts = r.get("dt") or r.get("timestamp")
        if isinstance(ts, str):
            try:
                ts = datetime.datetime.fromisoformat(ts)
            except ValueError:
                continue
        dv = r.get("distance")
        if ts is None or dv is None:
            continue
        if t0 is None:
            t0 = ts
        pts.append(((ts - t0).total_seconds(), float(dv)))

    if len(pts) < 2:
        # no trajectory: fall back to proportional scaling
        current = sum(float(l.get("total_timer_time", 0) or 0) for l in laps)
        factor = total_official / current if current > 0 else 1.0
        for l in laps:
            l["total_timer_time"] = float(l.get("total_timer_time", 0) or 0) * factor
        data.setdefault("session", {})["official_time"] = official_time
        return data

    d_off = pts[0][1]
    pts = [(t, d - d_off) for t, d in pts]

    def time_at(dist):
        """First moment the boat had covered `dist` metres."""
        prev = pts[0]
        for t, d in pts:
            if d >= dist:
                if d == prev[1]:
                    return t
                ratio = (dist - prev[1]) / (d - prev[1])
                return prev[0] + ratio * (t - prev[0])
            prev = (t, d)
        return pts[-1][0]

    cum = 0.0
    bounds = [0.0]
    for l in laps[:-1]:
        cum += float(l.get("total_distance", 0) or 0)
        bounds.append(min(max(time_at(cum), bounds[-1]), total_official))
    bounds.append(total_official)

    for l, a, b in zip(laps, bounds[:-1], bounds[1:]):
        dur = max(0.0, b - a)
        d = float(l.get("total_distance", 0) or 0)
        l["_aligned_time"] = dur
        if dur > 0:
            l["avg_speed"] = d / dur
            l["avg_500m_split"] = calculate_split(d / dur)

    # integer seconds that add up exactly to the official second count
    scaled = [l.get("_aligned_time", 0.0) for l in laps]
    target = int(total_official)
    rounded = [int(round(t)) for t in scaled]
    if rounded:
        diff = target - sum(rounded)
        longest = max(range(len(rounded)), key=lambda i: rounded[i])
        rounded[longest] = max(0, rounded[longest] + diff)
    for l, rt in zip(laps, rounded):
        l["total_timer_time"] = rt
        l["total_elapsed_time"] = rt

    session = data.setdefault("session", {})
    session["official_time"] = official_time
    session["total_timer_time"] = sum(rounded)
    session["total_elapsed_time"] = total_official
    dist = sum(float(l.get("total_distance", 0) or 0) for l in laps)
    if total_official > 0:
        session["avg_speed"] = dist / total_official
    return data


def work_cadence(laps):
    """Time-weighted average rating over work laps: sum(SPM * time) / sum(time).

    Laps with no rating (rest, or a sensor gap) are excluded: counting them in
    the denominator would drag the average down, while an unweighted mean would
    let a short high-rate set cancel a long steady piece.
    """
    prod = 0.0
    time = 0.0
    for l in laps or []:
        if l.get("type") == "Rest":
            continue
        spm = float(l.get("avg_cadence", 0) or 0)
        t = float(l.get("total_timer_time", 0) or 0)
        if spm > 0 and t > 0:
            prod += spm * t
            time += t
    return prod / time if time > 0 else 0.0


def calculate_weighted_average(records, key):
    """
    Calculate time-weighted average for a specific metric key using Trapezoidal rule.
    Expects records to have 'dt' (datetime) and 'data' (dict) or be direct dicts if pre-processed.
    """
    if not records or len(records) < 2:
        if records:
            # Single record fallback
            val = records[0].get("data", records[0]).get(key)
            return float(val) if val is not None else 0
        return 0

    total_area = 0.0
    total_time = 0.0
    
    # Extract valid points (time, value)
    points = []
    for r in records:
        # Handle both structure types (raw record vs processed wrapper)
        data_src = r.get("data", r)
        val = data_src.get(key)
        
        # timestamp key might vary ('dt' is usually added in preprocessing)
        ts = r.get("dt")
        
        if ts is not None and val is not None and str(val).replace('.','',1).isdigit():
             points.append((ts, float(val)))
             
    if len(points) < 2:
        return points[0][1] if points else 0
        
    for i in range(len(points) - 1):
        t1, v1 = points[i]
        t2, v2 = points[i+1]
        
        dt = (t2 - t1).total_seconds()
        if dt > 0:
            # Trapezoid area: average of values * duration
            area = ((v1 + v2) / 2) * dt
            total_area += area
            total_time += dt
            
    if total_time > 0:
        return total_area / total_time
    
    # Fallback to simple average if time difference is 0 (duplicate timestamps)
    return sum(p[1] for p in points) / len(points)

def create_lap_from_records(records_chunk):
    """Summarize a list of records into a Lap object."""
    if not records_chunk: return {}
    
    r_start = records_chunk[0]
    r_end = records_chunk[-1]
    
    t_start = r_start["dt"]
    t_end = r_end["dt"]
    duration = (t_end - t_start).total_seconds()
    if duration == 0: duration = 1 # avoid div/0
    
    # Distance
    dist_start = float(r_start.get("dist", 0) or 0)
    dist_end = float(r_end.get("dist", 0) or 0)
    total_dist = dist_end - dist_start
    # Fallback if dist not in wrapper
    if total_dist == 0 and "data" in r_start:
         d1 = float(r_start["data"].get("distance", 0) or 0)
         d2 = float(r_end["data"].get("distance", 0) or 0)
         total_dist = d2 - d1

    if total_dist < 0: total_dist = 0 
    
    # Averages
    avg_spd = total_dist / duration
    
    # Weighted Averages for Metrics
    avg_cad = calculate_weighted_average(records_chunk, "cadence")
    avg_hr = calculate_weighted_average(records_chunk, "heart_rate")
    avg_pwr = calculate_weighted_average(records_chunk, "power")

    # Min/Max Heart Rate from raw records
    hr_vals = []
    for r in records_chunk:
        hr = (r.get("heart_rate_smooth") or r.get("heart_rate") or
              (r.get("data", {}).get("heart_rate_smooth") or r.get("data", {}).get("heart_rate")))
        if hr and float(hr) > 0:
            hr_vals.append(float(hr))

    return {
        "start_time": t_start.isoformat(),
        "total_timer_time": duration,
        "total_elapsed_time": duration,
        "total_distance": total_dist,
        "avg_speed": avg_spd,
        "avg_cadence": int(round(avg_cad)),
        "avg_heart_rate": int(round(avg_hr)),
        "avg_power": int(round(avg_pwr)),
        "min_heart_rate": int(round(min(hr_vals))) if hr_vals else 0,
        "max_heart_rate": int(round(max(hr_vals))) if hr_vals else 0,
    }

def find_best_effort(records, target_dist_m):
    """
    Find the fastest continuous segment of 'target_dist_m' using a sliding window.
    Returns: { "pace": "1:45.0", "time": "3:30", "start_time": ... }
    """
    if not records or len(records) < 2:
        return None
        
    best_pace_seconds = float('inf')
    best_effort = None
    
    start_idx = 0
    end_idx = 0
    n = len(records)
    
    while end_idx < n:
        # Check current window distance
        # Original: Use raw distance from record
        d_start = float(records[start_idx].get("distance", 0) or 0)
        d_end = float(records[end_idx].get("distance", 0) or 0)
        dist_diff = d_end - d_start
        
        if dist_diff >= target_dist_m:
            # Valid window found. Calculate pace.
            t_start_str = records[start_idx].get("timestamp")
            t_end_str = records[end_idx].get("timestamp")
            
            if t_start_str and t_end_str:
                t_start = datetime.datetime.fromisoformat(str(t_start_str))
                t_end = datetime.datetime.fromisoformat(str(t_end_str))
                duration = (t_end - t_start).total_seconds()
                
                if duration > 0:
                    # Calculate split (time per 500m)
                    # speed = dist / duration
                    # split = 500 / speed = 500 * duration / dist
                    raw_speed = dist_diff / duration
                    split_seconds = 500 * duration / dist_diff
                    
                    if split_seconds < best_pace_seconds:
                        best_pace_seconds = split_seconds
                        
                        # Calculate normalized time for the exact target distance
                        # This avoids confusion where "Best 500m" shows time for 510m
                        normalized_duration = split_seconds * (target_dist_m / 500)
                        
                        m = int(normalized_duration // 60)
                        s = int(normalized_duration % 60)
                        
                        best_effort = {
                            "pace": calculate_split(dist_diff / duration),
                            "time": f"{m}:{s:02}",
                            "start_time": t_start_str,
                            "distance": round(dist_diff, 1)
                        }
            
            # Slide start window forward to find potentially tighter/faster segment
            start_idx += 1
        else:
            # Need more distance, expand window
            end_idx += 1
            
    return best_effort

def analyze_rowing(data, max_hr=190, resting_hr=60):
    """
    Perform specific rowing analysis.
    Recalculate average metrics for laps if they are missing/zero using record data.
    """
    session = data.get("session", {})
    laps = data.get("laps", [])
    records = data.get("records", [])
    
    # 500m Split calculation for Session
    avg_speed = session.get("avg_speed")
    session["avg_500m_split"] = calculate_split(avg_speed)

    parsed_records = []
    for r in records:
        ts_str = r.get("timestamp")
        if ts_str:
            try:
                dt = datetime.datetime.fromisoformat(str(ts_str))
                parsed_records.append({"dt": dt, "data": r})
            except ValueError:
                continue

    # Auto-segmentation if laps are sparse (e.g. steady state as one lap)
    segmentation_type = "original"
    if len(laps) <= 1 and records:
        new_laps = auto_segment(records)
        if new_laps:
            laps = new_laps
            data["laps"] = laps
            segmentation_type = "auto_segmented"
    
    data["segmentation_type"] = segmentation_type

    # Filter out invalid laps (0:00 duration) commonly found in C2 logs
    laps = [l for l in laps if float(l.get("total_timer_time", 0)) > 1.0]
    data["laps"] = laps

    # 500m Split calculation for Laps
    for i, lap in enumerate(laps):
        # Add index for display 1-based
        lap["lap_number"] = i + 1
        
        # Calculate speed - use avg_speed if available, otherwise calculate from distance/time
        lap_speed = lap.get("avg_speed")
        if not lap_speed or lap_speed == 0:
            # Fallback: calculate speed from distance and time
            dist = lap.get("total_distance", 0)
            time = lap.get("total_timer_time", 0)
            if dist > 0 and time > 0:
                lap_speed = dist / time
                lap["avg_speed"] = lap_speed  # Store for later use
        
        lap["avg_500m_split"] = calculate_split(lap_speed)
        
        # Check for missing/zero metrics
        metrics_to_fix = ["avg_cadence", "avg_heart_rate", "avg_power"]
        needs_fix = False
        for m in metrics_to_fix:
            val = lap.get(m)
            if val is None or val == 0:
                needs_fix = True
                break
        
        if needs_fix and lap.get("start_time") and lap.get("total_timer_time"):
            start_str = lap.get("start_time")
            try:
                start_dt = datetime.datetime.fromisoformat(str(start_str))
                duration_s = float(lap.get("total_timer_time"))
                end_dt = start_dt + datetime.timedelta(seconds=duration_s)
                
                # Filter records for this lap (keep wrapper with dt)
                lap_records = [
                    x for x in parsed_records 
                    if x["dt"] >= start_dt and x["dt"] < end_dt
                ]
                
                if lap_records:
                    # Backfill metrics using weighted average
                    if not lap.get("avg_cadence"):
                        val = calculate_weighted_average(lap_records, "cadence")
                        if val > 0: lap["avg_cadence"] = int(round(val))
                        
                    if not lap.get("avg_heart_rate"):
                        val = calculate_weighted_average(lap_records, "heart_rate")
                        if val > 0: lap["avg_heart_rate"] = int(round(val))

                    # Backfill min/max HR if missing
                    if not lap.get("min_heart_rate") or not lap.get("max_heart_rate"):
                        hr_vals = []
                        for x in lap_records:
                            hr = (x.get("heart_rate_smooth") or x.get("heart_rate") or
                                  (x.get("data", {}).get("heart_rate_smooth") or x.get("data", {}).get("heart_rate")) if "data" in x else 0)
                            if hr and float(hr) > 0:
                                hr_vals.append(float(hr))
                        if hr_vals:
                            if not lap.get("min_heart_rate"):
                                lap["min_heart_rate"] = int(round(min(hr_vals)))
                            if not lap.get("max_heart_rate"):
                                lap["max_heart_rate"] = int(round(max(hr_vals)))

                    if not lap.get("avg_power"):
                        val = calculate_weighted_average(lap_records, "power")
                        if val > 0: lap["avg_power"] = int(round(val))
                        
            except ValueError:
                pass
        
        # Ensure key metrics exist even if None (for consistent JSON)
        metrics = ["total_distance", "total_timer_time", "avg_cadence", "avg_heart_rate", "avg_power"]
        for m in metrics:
            if m not in lap:
                lap[m] = None

    # Final HR consistency pass: min/max can drift away from avg when segments are
    # merged or the device lap data is partial (a 10.8km block reported max 142
    # against an average of 148). Recompute boundaries from the record stream so
    # min <= avg <= max always holds.
    for lap in laps:
        if not lap.get("start_time") or not lap.get("total_timer_time"):
            continue
        try:
            s_dt = datetime.datetime.fromisoformat(str(lap["start_time"]))
            e_dt = s_dt + datetime.timedelta(seconds=float(lap["total_timer_time"]))
        except (ValueError, TypeError):
            continue
        win = [x for x in parsed_records if s_dt <= x["dt"] < e_dt]
        hr_vals = []
        for x in win:
            src = x.get("data") or x
            hr = src.get("heart_rate_smooth") or src.get("heart_rate")
            if hr and float(hr) > 0:
                hr_vals.append(float(hr))
        if not hr_vals:
            continue
        lo_hr, hi_hr = int(round(min(hr_vals))), int(round(max(hr_vals)))
        avg_hr = lap.get("avg_heart_rate") or 0
        if avg_hr < lo_hr or avg_hr > hi_hr or not avg_hr:
            weighted = calculate_weighted_average(win, "heart_rate")
            if weighted > 0:
                avg_hr = int(round(weighted))
                lap["avg_heart_rate"] = avg_hr
        lap["min_heart_rate"] = lo_hr
        lap["max_heart_rate"] = hi_hr

                
    # Calculate Best Efforts
    # Use cleaned data for best splits (per Strategy C)
    cleaned_records = preprocess_records(records)
    
    # [Reverted] Sanitize Rest Data in Records for Charting
    # User requested "straight line connection" instead of zero-drop.
    # We will handle this by filtering data in generate_pacing_chart instead.
    
    data["analysis"] = {}
    data["analysis"]["best_500m"] = find_best_effort(cleaned_records, 500)
    data["analysis"]["best_1k"] = find_best_effort(cleaned_records, 1000)
    data["analysis"]["best_2k"] = find_best_effort(cleaned_records, 2000)
    data["analysis"]["best_4k"] = find_best_effort(cleaned_records, 4000)
    data["analysis"]["best_10k"] = find_best_effort(cleaned_records, 10000)

    # Store for Charting
    data["processed_records"] = cleaned_records

    # Calculate Location Name (Centralized Logic)
    start_lat = None
    start_lon = None
    
    # Check session
    if "start_position_lat" in session and "start_position_long" in session:
         start_lat = session["start_position_lat"]
         start_lon = session["start_position_long"]
    # Check records fallback
    if not start_lat:
         for r in records[:500]: # Check first 500 records
             if r.get("position_lat") and r.get("position_long"):
                 start_lat = r["position_lat"]
                 start_lon = r["position_long"]
                 break
                 
    if start_lat and start_lon:
        data["location_name"] = get_location_name(start_lat, start_lon)
    else:
        data["location_name"] = None

    # HR Analysis (New)
    hr_analysis = {
        "max_hr_observed": 0,
        "avg_hr_observed": 0,
        "resting_hr_observed": 0,
        "max_hr_config": max_hr,
        "resting_hr_config": resting_hr,
        "zones": {} # UT2, UT1, AT, TR, AN
    }

    # Ensure we use processed records for HR analysis if avail, else raw
    recs_for_hr = data.get("processed_records", records)
    valid_hrs = [float(r.get("heart_rate", 0) or 0) for r in recs_for_hr if r.get("heart_rate")]
    valid_hrs = [h for h in valid_hrs if h > 0]
    
    if valid_hrs:
        hr_analysis["max_hr_observed"] = int(max(valid_hrs))
        hr_analysis["avg_hr_observed"] = int(sum(valid_hrs) / len(valid_hrs))
        hr_analysis["resting_hr_observed"] = int(min(valid_hrs))

        # Zone Calculation (HRR)
        # Target = (Max - Rest) * % + Rest
        hr_reserve = max_hr - resting_hr
        
        zones_defs = {
            "UT2": (0.55, 0.70),
            "UT1": (0.70, 0.80),
            "AT":  (0.80, 0.85),
            "TR":  (0.85, 0.95),
            "AN":  (0.95, 1.00)
        }
        
        zone_counts = {k: 0 for k in zones_defs}
        
        for hr in valid_hrs:
            # Calculate intensity %
            if hr_reserve > 0:
                intensity = (hr - resting_hr) / hr_reserve
            else:
                intensity = 0
            
            # Determine zone
            matched = False
            for z_name, (low, high) in zones_defs.items():
                if low <= intensity < high:
                    zone_counts[z_name] += 1
                    matched = True
                    break
            
            # Handle values >= 100% or slightly above AN range
            if not matched:
                if intensity >= 0.95: 
                    zone_counts["AN"] += 1
                # Values below 0.55 are effectively "Warmup/Rest" not categorized
        
        total_valid = len(valid_hrs)
        for z_name in zones_defs: # Preserves order
            seconds = zone_counts[z_name]
            if total_valid > 0:
                pct = round((seconds / total_valid) * 100, 1)
            else:
                pct = 0
            m, s = divmod(seconds, 60)
            hr_analysis["zones"][z_name] = {
                "seconds": seconds,
                "percent": pct,
                "time_str": f"{m}:{s:02}"
            }
            
    data["heart_rate_analysis"] = hr_analysis

    return data

def preprocess_records(records):
    """
    Data Cleaning & Smoothing (Strategy C - Phase 1).
    1. Filter outliers (SPM > 60).
    2. Apply Time-Based Moving Average smoothing (Window=3s).
    """
    cleaned = []
    prev_dt = None
    # 1. Outlier Removal & Timestamp Parsing

    for r in records:
        cad = float(r.get("cadence", 0) or 0)
        if cad > 60:
            continue
            
        # Parse timestamp immediately for time-based logic
        ts = r.get("timestamp")
        if ts:
             try:
                 r["dt"] = datetime.datetime.fromisoformat(str(ts))
                 if prev_dt:
                    r["delta_in_seconds"] = (r["dt"] - prev_dt).total_seconds()
                 else:
                    r["delta_in_seconds"] = 0   
                 prev_dt = r["dt"]
                 cleaned.append(r)
             except:
                 continue
                 
    if not cleaned: return []

    # Some exports start with a placeholder record that only carries a
    # timestamp and distance (no cadence/speed/HR). Downstream code indexes
    # those keys directly, so normalise them here instead of crashing.
    for r in cleaned:
        for k in ("cadence", "speed", "heart_rate"):
            if r.get(k) is None:
                r[k] = 0

    # 1.5 Double Cadence Correction (User Request: Merge 2 spikes into 1 stroke)
    # Phenomenon: 36spm/39spm detected in a 18spm steady state.
    # Logic: If val > 1.7 * local_median, assume double-counting and divide by 2.
    cad_values = [x["cadence"] for x in cleaned]
    n_len = len(cad_values)
    w_size = 7
    filtered_cad = list(cad_values)
    
    if n_len >= w_size:
        pad_width = w_size // 2
        for i in range(n_len):
            w_start = max(0, i - pad_width)
            w_end = min(n_len, i + pad_width + 1)
            window = cad_values[w_start:w_end]
            # Use median for robustness against the spike itself
            window.sort()
            local_med = window[len(window)//2]
            
            # Avoid division by zero or correcting logical sprints (e.g. >50)
            if local_med > 5: 
                if cad_values[i] > 1.7 * local_med:
                   # Detected double stroke! Halve it.
                   filtered_cad[i] = cad_values[i] / 2.0
    
    # Update cleaned records
    for i, r in enumerate(cleaned):
        r["cadence"] = filtered_cad[i]
    
    # 2. Time-Based Smoothing (Speed Only)
    # User Request "Enable Speed Smoothing" (2026-02-06)
    # Strategy: Smooth Speed (Window +/- 3s), Keep Cadence/HR Raw.

    # Use a centered window of ~3 seconds ( +/- 1.5s ).
    # Narrower than the original 6s to preserve brief speed collapses
    # that mark real rest starts. Wider windows smear short stops.
    WINDOW_HALF_SEC = 1.5
    
    smoothed = []
    n = len(cleaned)
    
    # Optimization: Moving window indices
    left_idx = 0
    right_idx = 0
    
    for i in range(n):
        curr_dt = cleaned[i]["dt"]
        min_dt = curr_dt - datetime.timedelta(seconds=WINDOW_HALF_SEC)
        max_dt = curr_dt + datetime.timedelta(seconds=WINDOW_HALF_SEC)
        
        # Advance left_idx until inside window
        while left_idx < n and cleaned[left_idx]["dt"] < min_dt:
            left_idx += 1
            
        # Advance right_idx until outside window
        if right_idx < left_idx: right_idx = left_idx
        while right_idx < n and cleaned[right_idx]["dt"] <= max_dt:
            right_idx += 1
            
        # Window is [left_idx, right_idx)
        window = cleaned[left_idx:right_idx]
        
        avg_speed = calculate_weighted_average(window, "speed") if window else 0
        
        new_r = cleaned[i].copy()
        new_r["speed_smooth"] = avg_speed
        # Keep Cadence and HR Raw (User Request)
        new_r["cadence_smooth"] = cleaned[i]["cadence"]
        new_r["heart_rate_smooth"] = float(cleaned[i].get("heart_rate", 0) or 0)
        
        smoothed.append(new_r)
        
    return smoothed

try:
    import ruptures as rpt
except ImportError:
    rpt = None

def find_segments_ruptures(records):
    """
    Use Ruptures (Change Point Detection) to find segments.
    Algorithm: Pelt (Pruned Exact Linear Time)
    Model: RBF (Radial Basis Function)
    Signal: Standardized Speed & Cadence
    """
    if not rpt:
        print("Ruptures not installed.")
        return []
        
    if not records:
        return []

    # 1. Prepare Signal with Time-Based Resampling
    # Extract arrays
    timestamps = []
    speeds_raw = []
    cads_raw = []
    hrs_raw = []
    
    start_dt = records[0]["dt"]
    
    for r in records:
        t_delta = (r["dt"] - start_dt).total_seconds()
        timestamps.append(t_delta)
        speeds_raw.append(float(r.get("speed", 0) or 0))
        cads_raw.append(float(r.get("cadence", 0) or 0))
        hrs_raw.append(float(r.get("heart_rate", 0) or 0))
        
    timestamps = np.array(timestamps)
    speeds_raw = np.array(speeds_raw)
    cads_raw = np.array(cads_raw)
    hrs_raw = np.array(hrs_raw)
    
    # Create Uniform Grid (1Hz)
    if len(timestamps) < 2: return []
    
    duration = timestamps[-1]
    if duration <= 0: return []
    
    # 1Hz grid: 0, 1, 2, ... duration
    t_grid = np.arange(0, duration + 1, 1.0)
    
    if len(t_grid) < 10: return []
    
    # Interpolate onto grid
    s_interp = np.interp(t_grid, timestamps, speeds_raw)
    c_interp = np.interp(t_grid, timestamps, cads_raw)
    h_interp = np.interp(t_grid, timestamps, hrs_raw)
    
    # 1.1 Zero-out gaps (Stops)
    # Find gaps in original data > 6 seconds (User requested 6s)
    gap_threshold = 6.0
    for i in range(len(timestamps) - 1):
        t_curr = timestamps[i]
        t_next = timestamps[i+1]
        if (t_next - t_curr) > gap_threshold:
            # Mask out this range in the interpolated grid
            # t_grid is 1Hz, so indices map directly to seconds roughly
            # Find indices in t_grid that fall strictly within the gap
            # We leave the boundary points to allow for some transition, but kill the middle
            mask = (t_grid > t_curr + 1.0) & (t_grid < t_next - 1.0)
            s_interp[mask] = 0.0
            c_interp[mask] = 0.0
            h_interp[mask] = 0.0

    # Standardize (Z-score) on the UNIFORM data
    s_mean, s_std = np.mean(s_interp), np.std(s_interp)
    c_mean, c_std = np.mean(c_interp), np.std(c_interp)
    h_mean, h_std = np.mean(h_interp), np.std(h_interp)
    
    s_std = s_std if s_std > 1e-6 else 1.0
    c_std = c_std if c_std > 1e-6 else 1.0
    h_std = h_std if h_std > 1e-6 else 1.0
    
    s_norm = (s_interp - s_mean) / s_std
    c_norm = (c_interp - c_mean) / c_std
    h_norm = (h_interp - h_mean) / h_std
    
    # Check if valid HR data is present
    # We no longer put h_norm in the Pelt signal because it causes "cardiac lag"
    # where the start of the work interval is grouped into the rest segment.
    # Instead, we rely on speed/cadence to find the exact physical boundaries,
    # and use the HR post-processing filter to keep only the ones with HR drops.
    signal = np.stack([s_norm, c_norm], axis=1)

    # 2. Apply Detection on Uniform Grid
    # Penalty: Lowered to 12 because we now have a strict post-processing filter 
    # to reject noise, but we need it to be sensitive enough to detect light paddle rests.
    algo = rpt.Pelt(model="rbf").fit(signal)
    penalty = 12
    breakpoints_time = algo.predict(pen=penalty) # These are INDICES in t_grid, which map 1:1 to SECONDS
    
    # 3. Map Time Breakpoints back to Record Indices
    # We need to find the record index closest to each time breakpoint
    breakpoints_indices = []
    
    # We use searchsorted to map time -> original index
    # timestamps is sorted time of original records
    # breakpoints_time (seconds) roughly maps to timestamps values
    
    for t_bkp in breakpoints_time:
        # t_bkp is time in seconds from start
        # Find index in timestamps where value >= t_bkp
        idx = np.searchsorted(timestamps, t_bkp)
        if idx >= len(records): 
            idx = len(records)
        breakpoints_indices.append(idx)
        
    raw_breakpoints = sorted(list(set(breakpoints_indices)))
    breakpoints_indices = []
    
    # Filter breakpoints to reject gradual HR drift, keep only significant drops/recoveries or speed changes
    for idx in raw_breakpoints:
        if idx == 0 or idx == len(records):
            breakpoints_indices.append(idx)
            continue
            
        # TIME-BASED 30-second window before and after (not index-based)
        # This prevents a small speed dip from "seeing" a large gap 30+ seconds later
        t_idx = timestamps[idx]
        
        hr_before = []
        spd_before = []
        for j in range(idx - 1, -1, -1):
            if t_idx - timestamps[j] > 30:
                break
            hr_val = float(records[j].get("heart_rate", 0) or 0)
            if hr_val > 0:
                hr_before.append(hr_val)
            spd_before.append(float(records[j].get("speed_smooth", 0) or 0))
        
        hr_after = []
        spd_after = []
        for j in range(idx, len(records)):
            if timestamps[j] - t_idx > 30:
                break
            hr_val = float(records[j].get("heart_rate", 0) or 0)
            if hr_val > 0:
                hr_after.append(hr_val)
            spd_after.append(float(records[j].get("speed_smooth", 0) or 0))
        
        mean_hr_before = sum(hr_before) / len(hr_before) if hr_before else 0
        mean_hr_after = sum(hr_after) / len(hr_after) if hr_after else 0
        
        mean_spd_before = sum(spd_before) / len(spd_before) if spd_before else 0
        mean_spd_after = sum(spd_after) / len(spd_after) if spd_after else 0
        
        speed_changed = abs(mean_spd_after - mean_spd_before) > 0.8
        hr_changed = abs(mean_hr_after - mean_hr_before) > 8.0  # Require sudden jump/drop of >8 bpm, ignoring gradual drift
        
        if speed_changed or hr_changed:
            breakpoints_indices.append(idx)
            
    # Force breakpoints at actual hardware gaps / auto-pauses (> 8 seconds)
    for i in range(1, len(records)):
        if (timestamps[i] - timestamps[i-1]) > 8.0:
            breakpoints_indices.append(i)
            
    breakpoints_indices = sorted(list(set(breakpoints_indices)))
            
    # Ensure end index is correct
    if not breakpoints_indices or breakpoints_indices[-1] != len(records):
        breakpoints_indices.append(len(records))

    
    segments = []
    start_idx = 0
    lap_num = 1
    
    for end_idx in breakpoints_indices:
        if end_idx <= start_idx: continue
        
        # Segment slice
        seg_records = records[start_idx:end_idx]
        if not seg_records: 
             start_idx = end_idx
             continue
        
        # Filter tiny segments (noise)
        duration_sec = 0
        try:
            t0 = seg_records[0]["dt"]
            t1 = seg_records[-1]["dt"]
            duration_sec = (t1 - t0).total_seconds()
        except: pass
        
        # For very short segments (< 5s or single record): don't discard, merge into next
        # This preserves rest data points that would otherwise be lost
        if duration_sec < 5 and len(seg_records) < 3:
             # Don't advance start_idx — these records merge into the next segment
             continue

        # Prepare chunk for create_lap_from_records
        compat_chunk = []
        for r in seg_records:
            compat_chunk.append({
                "dt": r["dt"],
                "dist": float(r.get("distance", 0) or 0),
                "data": r,
                "speed": r.get("speed_smooth", 0)
            })
            
        l_dict = create_lap_from_records(compat_chunk)
        l_dict["lap_number"] = lap_num
        
        # Auto-Classify Type
        # Type classification should use the WEIGHTED AVERAGES we just computed in create_lap_from_records
        # But create_lap_from_records doesn't calculate weighted average for Speed yet?
        # It does simple dist/time. Let's trust that for Speed as it's the physical reality.
        # But Cadence is weighted.
        
        avg_s = l_dict.get("avg_speed", 0)
        avg_c = l_dict.get("avg_cadence", 0)
        
        if avg_s > 2.5 and avg_c > 14:
            l_dict["type"] = "Work"
        elif avg_s < 2.0 or duration_sec < 30:
            l_dict["type"] = "Rest"
        else:
            l_dict["type"] = "Active" # Recovery paddling
            
        l_dict["phase"] = l_dict["type"]
            
        segments.append(l_dict)
        lap_num += 1
        start_idx = end_idx
    
    # --- Post-processing: merge consecutive Rest/Active segments ---
    merged = []
    for seg in segments:
        if merged and seg["type"] in ("Rest", "Active") and merged[-1]["type"] in ("Rest", "Active"):
            # Merge into previous rest segment
            prev = merged[-1]
            prev["total_timer_time"] = (prev.get("total_timer_time") or 0) + (seg.get("total_timer_time") or 0)
            prev["total_distance"] = (prev.get("total_distance") or 0) + (seg.get("total_distance") or 0)
            # Keep the earlier start_time, update end_time
            prev["end_time"] = seg.get("end_time") or seg.get("start_time")
            # Recalculate avg_speed from merged distance/time
            if prev["total_timer_time"] and prev["total_timer_time"] > 0:
                prev["avg_speed"] = prev["total_distance"] / prev["total_timer_time"]
            # Keep lower HR (rest trough)
            prev_hr = prev.get("avg_heart_rate") or 0
            seg_hr = seg.get("avg_heart_rate") or 0
            if prev_hr and seg_hr:
                prev["avg_heart_rate"] = min(prev_hr, seg_hr)
            elif seg_hr:
                prev["avg_heart_rate"] = seg_hr
            # Merge min/max HR
            prev_min = prev.get("min_heart_rate") or 999
            seg_min = seg.get("min_heart_rate") or 999
            prev_max = prev.get("max_heart_rate") or 0
            seg_max = seg.get("max_heart_rate") or 0
            if prev_min < 999 or seg_min < 999:
                prev["min_heart_rate"] = min(prev_min, seg_min)
            if prev_max > 0 or seg_max > 0:
                prev["max_heart_rate"] = max(prev_max, seg_max)
            # Reclassify merged segment
            if prev["avg_speed"] < 1.0:
                prev["type"] = "Rest"
            else:
                prev["type"] = "Active"
            prev["phase"] = prev["type"]
        else:
            merged.append(seg)
    segments = merged
    
    # --- Post-processing: absorb short Work segments (<60s) into adjacent Work ---
    # This handles tiny fragment segments created by gap-detection + Pelt double-cuts.
    MIN_WORK_DURATION = 60.0
    changed = True
    while changed:
        changed = False
        new_segments = []
        i = 0
        while i < len(segments):
            seg = segments[i]
            dur = seg.get("total_timer_time") or 0
            if seg["type"] == "Work" and dur < MIN_WORK_DURATION:
                # Find the best adjacent Work segment to merge into
                prev_work = new_segments[-1] if new_segments and new_segments[-1]["type"] == "Work" else None
                next_work = segments[i + 1] if (i + 1 < len(segments) and segments[i + 1]["type"] == "Work") else None
                
                target = None
                if prev_work and next_work:
                    # Merge into the one with closer avg_speed
                    diff_prev = abs((prev_work.get("avg_speed") or 0) - (seg.get("avg_speed") or 0))
                    diff_next = abs((next_work.get("avg_speed") or 0) - (seg.get("avg_speed") or 0))
                    target = prev_work if diff_prev <= diff_next else None
                    if target is None:
                        # Merge into next — will be handled when we process next
                        target = next_work
                elif prev_work:
                    target = prev_work
                elif next_work:
                    target = next_work
                
                if target is not None and target is prev_work:
                    # Absorb into previous
                    target["total_timer_time"] = (target.get("total_timer_time") or 0) + dur
                    target["total_distance"] = (target.get("total_distance") or 0) + (seg.get("total_distance") or 0)
                    target["end_time"] = seg.get("end_time") or seg.get("start_time")
                    if target["total_timer_time"] > 0:
                        target["avg_speed"] = target["total_distance"] / target["total_timer_time"]
                    # Weighted HR average
                    t_hr = target.get("avg_heart_rate") or 0
                    s_hr = seg.get("avg_heart_rate") or 0
                    t_dur = (target.get("total_timer_time") or 1) - dur
                    if t_hr and s_hr and (t_dur + dur) > 0:
                        target["avg_heart_rate"] = round((t_hr * t_dur + s_hr * dur) / (t_dur + dur))
                    changed = True
                    i += 1
                    continue
                elif target is not None and target is next_work:
                    # Absorb into next — prepend current into next
                    target["total_timer_time"] = (target.get("total_timer_time") or 0) + dur
                    target["total_distance"] = (target.get("total_distance") or 0) + (seg.get("total_distance") or 0)
                    target["start_time"] = seg.get("start_time") or target.get("start_time")
                    if target["total_timer_time"] > 0:
                        target["avg_speed"] = target["total_distance"] / target["total_timer_time"]
                    t_hr = target.get("avg_heart_rate") or 0
                    s_hr = seg.get("avg_heart_rate") or 0
                    t_dur = (target.get("total_timer_time") or 1) - dur
                    if t_hr and s_hr and (t_dur + dur) > 0:
                        target["avg_heart_rate"] = round((t_hr * t_dur + s_hr * dur) / (t_dur + dur))
                    changed = True
                    i += 1
                    continue
            
            new_segments.append(seg)
            i += 1
        segments = new_segments
    
    # --- Post-processing: trim trailing Rest segment ---
    if segments and segments[-1]["type"] in ("Rest", "Active"):
        segments.pop()
    
    # Re-number lap_number sequentially
    for i, seg in enumerate(segments):
        seg["lap_number"] = i + 1
        
    return segments

def find_segments_adaptive(records):
    """
    HR Valley-Based Adaptive Segmentation.

    Core idea: HR valleys (not intensity dips) are the most reliable rest markers.
    HR lags behind physical changes, so the valley bottom confirms a genuine rest
    happened. We then backtrack from each valley to find where pace/cadence began
    falling — that's the actual rest start.

    Algorithm:
    1. Smooth HR and find local minima where HR drops > 8 bpm from prior peak
    2. Validate each valley: nearby pace slowdown (>15%) OR cadence collapse (<12 spm or >40% drop)
    3. Backtrack from valley to find rest start (pace/cadence declining)
    4. Forward from valley to find rest end (pace recovering)
    5. Merge valleys < 2min apart, build final segments
    """
    if not records or len(records) < 10:
        return []

    n = len(records)

    # --- Extract arrays ---
    hr = np.zeros(n)
    spd = np.zeros(n)
    cad = np.zeros(n)
    timestamps = []

    for i, r in enumerate(records):
        hr[i] = float(r.get("heart_rate_smooth", 0) or 0)
        spd[i] = float(r.get("speed_smooth", 0) or 0)
        cad[i] = float(r.get("cadence_smooth", 0) or 0)
        timestamps.append(r["dt"])

    has_hr = np.any(hr > 0)
    if not has_hr:
        return _find_segments_no_hr(records)

    # --- Step 1: Smooth HR and find valley candidates ---
    hr_s = _smooth_rolling_median(hr, window=5)
    valleys = _find_hr_valleys(hr_s, timestamps, min_drop_bpm=8, look_sec=30)
    if not valleys:
        return _fallback_single_block(records)

    # --- Step 2 & 3: Backtrack from each valley, then validate the FULL rest segment ---
    VALLEY_WINDOW_SEC = 20

    rest_breaks = []
    for v in valleys:
        vi = v["idx"]

        # Reference: pace/cadence from 60-120s before the valley.
        # HR lags 20-40s behind the physical stop, so the 60s window right
        # before the valley often overlaps the slowdown/rest. Shifting the
        # window earlier ensures ref is sampled from genuine work.
        ref_end_idx = max(0, vi - _sec_to_idx(timestamps, vi, 60))
        ref_start_idx = max(0, vi - _sec_to_idx(timestamps, vi, 120))
        if ref_end_idx > ref_start_idx:
            ref_spd = np.mean(spd[ref_start_idx:ref_end_idx])
            ref_cad = np.mean(cad[ref_start_idx:ref_end_idx])
        elif ref_end_idx > 0:
            ref_spd = np.mean(spd[ref_start_idx:ref_end_idx])
            ref_cad = np.mean(cad[ref_start_idx:ref_end_idx])
        else:
            ref_spd = np.mean(spd[spd > 0.5]) if np.any(spd > 0.5) else 0
            ref_cad = np.mean(cad[cad > 5]) if np.any(cad > 5) else 0

        # Backtrack to find rest start: where pace OR cadence starts falling.
        # Require TWO consecutive non-rest points to stop — a single noise point
        # (e.g. paddle bump) shouldn't cut off backtracking into the real slowdown.
        bt_start = max(0, vi - _sec_to_idx(timestamps, vi, 90))
        rest_start = vi
        non_rest_streak = 0
        for j in range(vi, bt_start, -1):
            # Backward-weighted (4 behind, 1 ahead). 1 forward point catches
            # bi-modal slowdowns (slow → paddle → stop) without dragging the
            # mean down from deep inside the rest.
            local_spd = np.mean(spd[max(0, j-4):min(n, j+2)])
            local_cad = np.mean(cad[max(0, j-4):min(n, j+2)])
            if local_spd < ref_spd * 0.85 or (local_cad < max(8, ref_cad * 0.60) and local_spd < ref_spd * 0.95):
                rest_start = j
                non_rest_streak = 0
            else:
                non_rest_streak += 1
                if non_rest_streak >= 2:
                    break

        # Forward to find rest end: where pace AND cadence FULLY recover.
        # Light paddling at moderate speed but low cadence shouldn't end the rest.
        # Require speed > 92% of work speed — marginal paddling at 85-90% is
        # still part of the recovery, not a true restart.
        ft_end = min(n, vi + _sec_to_idx(timestamps, vi, 120))
        rest_end = vi
        for j in range(vi, ft_end):
            local_spd = np.mean(spd[max(0, j-3):min(n, j+4)])
            local_cad = np.mean(cad[max(0, j-3):min(n, j+4)])
            if local_spd > ref_spd * 0.92 or (local_spd > ref_spd * 0.85 and local_cad > ref_cad * 0.70):
                rest_end = j
                break
        else:
            rest_end = min(ft_end, n - 1)

        # --- Validate the ENTIRE rest segment ---
        if rest_end <= rest_start + 1:
            continue

        rest_spd = np.mean(spd[rest_start:rest_end])
        rest_cad = np.mean(cad[rest_start:rest_end])
        rest_dur = (timestamps[rest_end-1] - timestamps[rest_start]).total_seconds()

        # A real rest must have significant speed drop.
        # Two ways to qualify: (a) average rest speed < 75% of work speed, or
        # (b) speed bottomed out below 35% of work speed (boat nearly stopped).
        # The second path catches short rests where transitional paddling
        # raises the average but the boat genuinely came to a standstill.
        rest_min_spd = np.min(spd[rest_start:rest_end])
        if rest_spd >= ref_spd * 0.75 and rest_min_spd >= ref_spd * 0.35:
            continue

        # Duration sanity: rest should be at least 15s
        if rest_dur < 8:
            continue

        # Check HR: rest HR must be notably lower than the valley's prior peak.
        # Using the valley peak is more robust than a local window — it ensures
        # the rest segment genuinely cooled down from the work intensity.
        hr_during = np.mean(hr[rest_start:rest_end])
        hr_declining = hr_during < v["hr_peak"] - 5

        if not hr_declining:
            continue

        rest_breaks.append({
            "rest_start": rest_start,
            "rest_end": rest_end,
            "rest_dur": rest_dur,
            "rest_spd": rest_spd,
            "rest_cad": rest_cad,
            "ref_spd": ref_spd,
            "ref_cad": ref_cad,
            "hr_valley": v["hr_valley"],
            "hr_drop": v["drop"],
        })

    if not rest_breaks:
        return _fallback_single_block(records)

    # --- Merge with gap-based rests (hardware auto-pauses) ---
    gap_rests = _find_gap_rests(records, timestamps)
    if gap_rests:
        rest_breaks = _merge_rest_breaks(rest_breaks, gap_rests, timestamps)

    # --- Step 4: Merge close rest breaks (< 2 min apart) ---
    # Only merge if the gap between rests doesn't contain meaningful work.
    # A burst of high-intensity work between two short rests is an interval,
    # not part of the same rest block. Without this check, crew boat interval
    # sessions get collapsed into a single giant "Rest" segment.
    merged = []
    for rb in rest_breaks:
        if merged and rb["rest_start"] - merged[-1]["rest_end"] < _sec_to_idx(timestamps, merged[-1]["rest_end"], 120):
            # Check the gap between the two rests for real work
            gap_start = merged[-1]["rest_end"]
            gap_end = rb["rest_start"]
            if gap_end > gap_start + 3:
                gap_spd = np.mean(spd[gap_start:gap_end])
                gap_hr_max = np.max(hr[gap_start:gap_end])
                gap_hr_min = np.min(hr[gap_start:gap_end])
                # If the gap speed is significantly higher than the average rest
                # speed (gap > 1.5x combined rest avg) AND HR surged, this is
                # a real work interval. Compare against both rest blocks.
                rest1_spd = merged[-1].get("rest_spd", 0) or np.mean(spd[merged[-1]["rest_start"]:merged[-1]["rest_end"]])
                rest2_spd = rb.get("rest_spd", 0) or np.mean(spd[rb["rest_start"]:rb["rest_end"]])
                avg_rest_spd = (rest1_spd + rest2_spd) / 2 if (rest1_spd + rest2_spd) > 0 else gap_spd
                gap_speed_ratio = gap_spd / max(avg_rest_spd, 0.5)
                hr_swing = gap_hr_max - gap_hr_min
                # Real work: gap speed > 1.5x rest speed AND HR swings > 10 bpm
                if gap_speed_ratio > 1.5 and hr_swing > 10:
                    merged.append(rb)
                    continue

            merged[-1]["rest_end"] = max(merged[-1]["rest_end"], rb["rest_end"])
            merged[-1]["rest_dur"] = (timestamps[merged[-1]["rest_end"]-1] - timestamps[merged[-1]["rest_start"]]).total_seconds()
        else:
            merged.append(rb)

    # --- Step 5: Build segments ---
    segments = []
    cursor = 0
    lap_num = 1

    for rb in merged:
        rs = rb["rest_start"]
        re = rb["rest_end"]

        # Work segment before this rest
        if rs > cursor + 2:
            seg = _build_segment(records, cursor, rs, lap_num, "Work")
            if seg:
                seg["_start_idx"] = cursor
                seg["_end_idx"] = rs
                segments.append(seg)
                lap_num += 1

        # Rest segment
        if re > rs + 1:
            seg = _build_segment(records, rs, re, lap_num, "Rest")
            if seg:
                seg["_start_idx"] = rs
                seg["_end_idx"] = re
                segments.append(seg)
                lap_num += 1

        cursor = re

    # Final work segment
    if cursor + 2 < n:
        seg = _build_segment(records, cursor, n, lap_num, "Work")
        if seg:
            seg["_start_idx"] = cursor
            seg["_end_idx"] = n
            segments.append(seg)

    # --- Post-process: reclassify, merge, THEN split pace bursts ---
    segments = _postprocess_segments(segments)
    # Pace burst split runs AFTER merge so sprint segments don't get re-merged
    segments = _split_pace_bursts(segments, records, spd, hr, timestamps)
    return segments


# --- HR Valley Helpers ---

def _smooth_rolling_median(arr, window=5):
    """Rolling median filter. Handles edges by shrinking window."""
    out = np.zeros_like(arr)
    half = window // 2
    for i in range(len(arr)):
        lo, hi = max(0, i - half), min(len(arr), i + half + 1)
        out[i] = np.median(arr[lo:hi])
    return out


def _find_hr_valleys(hr, timestamps, min_drop_bpm=6, look_sec=20):
    """
    Find HR dips that represent genuine rest bottoms.
    Uses non-strict local minima and checks HR drop from prior peak.

    Key: we look for HR TRANSITIONS — points where the HR trend shifts from
    climbing (or plateau) to declining, validated by a meaningful drop from
    a recent peak. This catches short rests where HR doesn't form a deep valley.
    """
    n = len(hr)
    if n < 3:
        return []

    valleys = []

    for i in range(1, n - 1):
        # Non-strict local minimum: HR not higher than either neighbor
        if hr[i] > hr[i-1] or hr[i] > hr[i+1]:
            continue

        # Find prior peak within 2× look_sec before this point
        pk_lo = max(0, i - _sec_to_idx(timestamps, i, look_sec * 2))
        pk_hi = i
        if pk_hi <= pk_lo:
            continue

        peak_val = np.max(hr[pk_lo:pk_hi])
        drop = peak_val - hr[i]

        if drop < min_drop_bpm:
            continue

        # Avoid duplicates: skip if a nearby index already recorded a valley
        # and this one is less significant
        half_win = _sec_to_idx(timestamps, i, look_sec // 2)
        is_duplicate = False
        for v in valleys:
            if abs(v["idx"] - i) < half_win:
                if v["drop"] >= drop:
                    is_duplicate = True
                    break
        if is_duplicate:
            continue

        valleys.append({
            "idx": i,
            "hr_valley": hr[i],
            "hr_peak": peak_val,
            "drop": drop,
        })

    # Sort by drop significance (largest first) and deduplicate
    valleys.sort(key=lambda v: v["drop"], reverse=True)
    final = []
    for v in valleys:
        half_win = _sec_to_idx(timestamps, v["idx"], look_sec)
        if not any(abs(v2["idx"] - v["idx"]) < half_win for v2 in final):
            final.append(v)

    # Return in chronological order
    final.sort(key=lambda v: v["idx"])
    return final


def _sec_to_idx(timestamps, center_idx, seconds):
    """Convert seconds to approximate index count around center_idx."""
    if center_idx <= 0 or center_idx >= len(timestamps):
        return int(seconds)  # rough fallback
    # Estimate data rate around this point
    look = min(20, len(timestamps) - center_idx - 1, center_idx)
    if look < 2:
        return int(seconds)
    t_before = timestamps[center_idx - look]
    t_after = timestamps[min(len(timestamps) - 1, center_idx + look)]
    rate = (2 * look) / max((t_after - t_before).total_seconds(), 1)
    return max(1, int(seconds * rate))


def _build_segment(records, start_idx, end_idx, lap_num, seg_type):
    """Create a lap dict from record slice. Returns None if too small."""
    if end_idx <= start_idx or end_idx > len(records):
        return None
    seg_records = records[start_idx:end_idx]
    compat = _make_compat_chunk(seg_records)
    l_dict = create_lap_from_records(compat)
    if not l_dict or l_dict.get("total_distance", 0) < 10:
        return None
    l_dict["lap_number"] = lap_num
    l_dict["type"] = seg_type
    l_dict["phase"] = seg_type
    return l_dict


def _find_segments_no_hr(records):
    """
    Speed-drop segmentation for sessions without HR data.

    Without HR, we can't confirm rest physiologically. Instead we anchor on
    speed-collapse events — moments where the boat genuinely slows to a crawl.
    Cadence is used as a relative validator (has it dropped meaningfully?).

    Algorithm:
    1. Find speed-collapse runs: speed < 35% of session median for > 10s
    2. Validate: cadence also dropped > 30% from reference
    3. Backtrack to find rest start, forward to find rest end
    4. Build segments
    """
    if not records or len(records) < 10:
        return []

    n = len(records)
    spd = np.zeros(n)
    cad = np.zeros(n)
    timestamps = []

    for i, r in enumerate(records):
        spd[i] = float(r.get("speed_smooth", 0) or 0)
        cad[i] = float(r.get("cadence_smooth", 0) or 0)
        timestamps.append(r["dt"])

    # Session baseline: median speed of non-zero points
    nonzero_spd = spd[spd > 0.5]
    if len(nonzero_spd) < 10:
        return _fallback_single_block(records)
    median_spd = np.median(nonzero_spd)

    # --- Step 1: Find speed-collapse runs (speed < 35% of median for > 10s) ---
    SPEED_COLLAPSE_RATIO = 0.35
    MIN_COLLAPSE_SEC = 10

    collapse_thresh = median_spd * SPEED_COLLAPSE_RATIO
    collapse_runs = []
    in_collapse = False
    collapse_start = 0

    for i in range(n):
        if spd[i] < collapse_thresh:
            if not in_collapse:
                collapse_start = i
                in_collapse = True
        else:
            if in_collapse:
                dur = (timestamps[i-1] - timestamps[collapse_start]).total_seconds()
                if dur >= MIN_COLLAPSE_SEC:
                    collapse_runs.append((collapse_start, i, dur))
                in_collapse = False

    if in_collapse:
        dur = (timestamps[-1] - timestamps[collapse_start]).total_seconds()
        if dur >= MIN_COLLAPSE_SEC:
            collapse_runs.append((collapse_start, n, dur))

    if not collapse_runs:
        return _fallback_single_block(records)

    # --- Step 2 & 3: Validate with cadence, find rest boundaries ---
    rest_breaks = []
    for cs, ce, cdur in collapse_runs:
        # Collapse center (lowest speed point)
        collapse_center = cs + np.argmin(spd[cs:ce])

        # Reference from 60s before collapse
        ref_lo = max(0, collapse_center - _sec_to_idx(timestamps, collapse_center, 60))
        ref_spd = np.mean(spd[ref_lo:collapse_center]) if collapse_center > ref_lo else median_spd
        ref_cad = np.mean(cad[ref_lo:collapse_center]) if collapse_center > ref_lo else np.median(cad[cad > 8])

        # Validate: speed must be genuinely near-zero (not a slow paddle)
        collapse_spd = np.mean(spd[cs:ce])
        if collapse_spd > median_spd * 0.50:
            # Speed didn't collapse enough — this is just slow rowing, not a stop
            continue

        # Backtrack: where did speed start falling?
        bt_start = max(0, collapse_center - _sec_to_idx(timestamps, collapse_center, 90))
        rest_start = collapse_center
        for j in range(collapse_center, bt_start, -1):
            local_spd = np.mean(spd[max(0, j-3):min(n, j+4)])
            if local_spd < ref_spd * 0.85:
                rest_start = j
            else:
                break

        # Forward: where does speed recover?
        ft_end = min(n, collapse_center + _sec_to_idx(timestamps, collapse_center, 120))
        rest_end = collapse_center
        for j in range(collapse_center, ft_end):
            local_spd = np.mean(spd[max(0, j-3):min(n, j+4)])
            if local_spd > ref_spd * 0.80:
                rest_end = j
                break
        else:
            rest_end = min(ft_end, n - 1)

        if rest_end <= rest_start + 1:
            continue

        rest_spd = np.mean(spd[rest_start:rest_end])
        rest_dur = (timestamps[rest_end-1] - timestamps[rest_start]).total_seconds()

        if rest_dur < 8:
            continue

        rest_breaks.append({
            "rest_start": rest_start,
            "rest_end": rest_end,
            "rest_dur": rest_dur,
            "rest_spd": rest_spd,
            "ref_spd": ref_spd,
        })

    if not rest_breaks:
        return _fallback_single_block(records)

    # --- Merge with gap-based rests ---
    gap_rests = _find_gap_rests(records, timestamps)
    if gap_rests:
        rest_breaks = _merge_rest_breaks(rest_breaks, gap_rests, timestamps)

    # --- Step 4: Merge close breaks ---
    merged = []
    for rb in rest_breaks:
        if merged and rb["rest_start"] - merged[-1]["rest_end"] < _sec_to_idx(timestamps, merged[-1]["rest_end"], 120):
            merged[-1]["rest_end"] = max(merged[-1]["rest_end"], rb["rest_end"])
        else:
            merged.append(rb)

    # --- Step 5: Build segments ---
    segments = []
    cursor = 0
    lap_num = 1

    for rb in merged:
        rs, re = rb["rest_start"], rb["rest_end"]

        if rs > cursor + 2:
            seg = _build_segment(records, cursor, rs, lap_num, "Work")
            if seg:
                seg["_start_idx"] = cursor
                seg["_end_idx"] = rs
                segments.append(seg)
                lap_num += 1

        if re > rs + 1:
            seg = _build_segment(records, rs, re, lap_num, "Rest")
            if seg:
                seg["_start_idx"] = rs
                seg["_end_idx"] = re
                segments.append(seg)
                lap_num += 1

        cursor = re

    if cursor + 2 < n:
        seg = _build_segment(records, cursor, n, lap_num, "Work")
        if seg:
            seg["_start_idx"] = cursor
            seg["_end_idx"] = n
            segments.append(seg)

    # --- Post-process: reclassify, merge, split pace bursts ---
    segments = _postprocess_segments(segments)
    segments = _split_pace_bursts(segments, records, spd, np.zeros(n), timestamps)
    return segments


def _fallback_single_block(records):
    """Single clean block — no rest breaks detected."""
    seg = _build_segment(records, 0, len(records), 1, "Work")
    return [seg] if seg else []


def _find_gap_rests(records, timestamps):
    """
    Find unambiguous rest breaks from hardware data gaps.
    SpeedCoach normally records every 3-4s. Gaps > 3x median (min 10s)
    indicate the rower stopped recording (auto-pause / genuine rest).
    """
    if len(records) < 20:
        return []

    # Calculate median gap
    gaps = []
    for i in range(1, min(len(timestamps), 200)):
        g = (timestamps[i] - timestamps[i-1]).total_seconds()
        if g > 0:
            gaps.append(g)
    median_gap = np.median(gaps) if gaps else 4.0
    threshold = max(median_gap * 2.5, 8.0)

    rest_breaks = []
    n = len(records)
    for i in range(1, n):
        g = (timestamps[i] - timestamps[i-1]).total_seconds()
        if g > threshold:
            # The gap itself marks the transition. Don't expand far backward —
            # valley-based detection handles the precise slowdown boundary.
            # Expanding by 1 index captures adjacent transitional data only.
            rest_start = max(0, i - 1 - 1)
            rest_end = min(n, i + 3)

            # Validate: the gap must coincide with an actual speed drop
            # Check speed in a small window around the gap
            check_lo = max(0, i - 1 - 5)
            check_hi = min(n, i + 5)
            gap_spd = np.mean([float(records[j].get("speed_smooth", 0) or 0)
                               for j in range(check_lo, check_hi) if j < n])

            # Get session median speed for reference
            all_spd = np.array([float(r.get("speed_smooth", 0) or 0) for r in records
                               if float(r.get("speed_smooth", 0) or 0) > 0.5])
            median_spd = np.median(all_spd) if len(all_spd) > 10 else 3.0

            # Gap is a rest if: surrounding speed drops OR HR drops significantly
            hr_before = np.mean([float(records[j].get("heart_rate", 0) or 0)
                                for j in range(max(0, i-10), i) if float(records[j].get("heart_rate", 0) or 0) > 0])
            hr_after = np.mean([float(records[j].get("heart_rate", 0) or 0)
                               for j in range(i, min(n, i+5)) if float(records[j].get("heart_rate", 0) or 0) > 0])
            hr_drop = hr_before - hr_after if hr_before > 0 and hr_after > 0 else 0
            if gap_spd > median_spd * 0.65 and hr_drop < 10:
                continue

            rest_breaks.append({
                "rest_start": rest_start,
                "rest_end": rest_end,
                "rest_dur": g,
                "source": "gap",
            })

    return rest_breaks


def _merge_rest_breaks(existing, gaps, timestamps):
    """Merge gap-detected rests with algorithm-detected rests, deduplicating overlaps."""
    all_breaks = list(existing) + list(gaps)
    if not all_breaks:
        return []

    # Sort by rest_start
    all_breaks.sort(key=lambda r: r["rest_start"])

    merged = []
    for rb in all_breaks:
        if merged and rb["rest_start"] <= merged[-1]["rest_end"] + _sec_to_idx(timestamps, merged[-1]["rest_end"], 10):
            # Overlap or very close — merge.
            # Gap rests use a fixed offset for rest_start, which is less precise
            # than valley-backtracked boundaries. When a gap overlaps a valley
            # rest, keep the valley's start and only extend the end from the gap.
            if rb.get("source") == "gap" and merged[-1].get("source") != "gap":
                merged[-1]["rest_end"] = max(merged[-1]["rest_end"], rb["rest_end"])
            else:
                merged[-1]["rest_start"] = min(merged[-1]["rest_start"], rb["rest_start"])
                merged[-1]["rest_end"] = max(merged[-1]["rest_end"], rb["rest_end"])
            merged[-1]["rest_dur"] = max(
                merged[-1].get("rest_dur", 0),
                (timestamps[min(merged[-1]["rest_end"], len(timestamps)-1)] -
                 timestamps[merged[-1]["rest_start"]]).total_seconds()
            )
        else:
            merged.append(dict(rb))

    return merged


def _split_pace_bursts(segments, records, spd, hr, timestamps):
    """
    Split long Work segments at cadence bursts (sprints embedded in steady state).

    Uses _start_idx / _end_idx stored on each segment during build.
    Returns a NEW list — does not mutate input segments.
    """
    if not segments or len(records) < 10:
        return list(segments)

    cad_arr = np.zeros(len(records))
    for i, r in enumerate(records):
        cad_arr[i] = float(r.get("cadence_smooth", 0) or 0)

    SPRINT_CADENCE = 30
    MIN_BURST_SEC = 10
    MIN_SEG_DUR = 120

    result = []
    lap_num = 1

    for seg in segments:
        si = seg.get("_start_idx")
        ei = seg.get("_end_idx")
        is_long_work = (si is not None and ei is not None
                        and seg["type"] == "Work"
                        and (seg.get("total_timer_time", 0) or 0) >= MIN_SEG_DUR
                        and (ei - si) >= 20)

        if not is_long_work:
            # Pass through unchanged
            seg.pop("_start_idx", None)
            seg.pop("_end_idx", None)
            seg["lap_number"] = lap_num
            result.append(seg)
            lap_num += 1
            continue

        # Scan for cadence bursts
        seg_cad = cad_arr[si:ei]
        bursts = []  # list of (start, end) index pairs relative to segment start
        in_burst = False
        b_start = 0
        b_last = 0

        for j in range(len(seg_cad)):
            if seg_cad[j] > SPRINT_CADENCE:
                if not in_burst:
                    in_burst = True
                    b_start = j
                b_last = j
            elif in_burst and (j - b_last) >= 4:
                burst_dur = (timestamps[si + b_last] - timestamps[si + b_start]).total_seconds()
                if burst_dur >= MIN_BURST_SEC:
                    # Validate: a real sprint must have significantly higher
                    # speed than the surrounding steady state. Warmup cadence
                    # spikes (30+ spm at slow pace) are NOT sprints.
                    burst_spd = np.mean(spd[si + b_start:si + b_last + 1])
                    seg_avg_spd = np.mean(spd[si:ei])
                    if burst_spd > seg_avg_spd * 1.15:
                        bursts.append((b_start, b_last + 1))
                in_burst = False

        if not bursts:
            # No bursts found, keep original
            seg.pop("_start_idx", None)
            seg.pop("_end_idx", None)
            seg["lap_number"] = lap_num
            result.append(seg)
            lap_num += 1
            continue

        # Split the segment at burst boundaries
        cursor = 0
        for bs, be in bursts:
            if bs > cursor + 2:
                sub = _build_segment(records, si + cursor, si + bs, lap_num, "Work")
                if sub and sub.get("total_distance", 0) >= 10:
                    result.append(sub)
                    lap_num += 1
            burst_seg = _build_segment(records, si + bs, si + be, lap_num, "Work")
            if burst_seg and burst_seg.get("total_distance", 0) >= 10:
                result.append(burst_seg)
                lap_num += 1
            cursor = be

        # Remaining after last burst
        if cursor < (ei - si) - 2:
            rem = _build_segment(records, si + cursor, ei, lap_num, "Work")
            if rem and rem.get("total_distance", 0) >= 10:
                result.append(rem)
                lap_num += 1

    for s in result:
        s.pop("_start_idx", None)
        s.pop("_end_idx", None)

    return result


def _postprocess_segments(segments):
    """Trim noise, merge consecutive same-type segments."""
    if not segments:
        return []

    # Trim leading noise
    while segments:
        s = segments[0]
        if (s.get("total_timer_time") or 0) < 30 and (s.get("total_distance") or 0) < 80:
            segments.pop(0)
        else:
            break

    # Trim trailing noise
    while len(segments) >= 2:
        s = segments[-1]
        if (s.get("total_timer_time") or 0) < 40 and (s.get("total_distance") or 0) < 120:
            segments.pop()
        else:
            break

    # --- Reclassify "Rest" segments that are actually active work ---
    # In crew boats and interval sessions, "rest" between pieces can be at
    # moderate pace (2:20-2:40/500m) with elevated HR — not genuine rest.
    # If a "Rest" segment's average speed exceeds 85% of the session median
    # work speed, it's active recovery / light work, not true rest.
    # (Raised from 70% so short turn-around / genuine rest segments with a
    # moderate average speed are not misclassified as work.)
    if segments:
        work_speeds = [s["avg_speed"] for s in segments
                       if s["type"] == "Work" and s.get("avg_speed", 0) > 0.5]
        if work_speeds:
            import numpy as np
            median_work_speed = np.median(work_speeds)
            for i, seg in enumerate(segments):
                if seg["type"] != "Rest":
                    continue
                seg_spd = seg.get("avg_speed", 0) or 0
                if seg_spd <= median_work_speed * 0.85:
                    continue
                # --- Guard: keep short genuine rest segments as Rest ---
                # A short segment (turn-around / drift) can have a moderate
                # average speed because the segment boundary wraps in faster
                # records, but its HR drops well below the adjacent work
                # segments. In that case it is genuine rest, not light work.
                seg_dist = seg.get("total_distance", 0) or 0
                seg_time = seg.get("total_timer_time", 0) or 0
                seg_hr = seg.get("avg_heart_rate", 0) or 0
                if seg_dist < 250 and seg_time < 90 and seg_hr > 0:
                    # Average HR of adjacent non-rest segments
                    adj_hrs = []
                    for j in (i - 1, i + 1):
                        if 0 <= j < len(segments) and segments[j]["type"] != "Rest":
                            h = segments[j].get("avg_heart_rate", 0) or 0
                            if h > 0:
                                adj_hrs.append(h)
                    if adj_hrs and seg_hr < (sum(adj_hrs) / len(adj_hrs)) - 8:
                        continue  # genuine rest — keep as Rest
                seg["type"] = "Work"
                seg["phase"] = "Work"

    # --- Absorb tiny transitional Work fragments ---
    # Very short Work segments (<60s, <120m, cadence <30) at slow pace are
    # typically boundary artifacts from the segmentation algorithm, not real
    # work intervals. Merge them into the adjacent segment with closest pace.
    ABSORB_MAX_SEC = 60
    ABSORB_MAX_M = 120
    ABSORB_MAX_CAD = 30
    for i in range(len(segments) - 1, 0, -1):
        seg = segments[i]
        if (seg["type"] == "Work"
                and (seg.get("total_timer_time", 0) or 0) < ABSORB_MAX_SEC
                and (seg.get("total_distance", 0) or 0) < ABSORB_MAX_M
                and (seg.get("avg_cadence", 0) or 0) <= ABSORB_MAX_CAD):
            # Find adjacent segment with closer pace
            prev = segments[i - 1]
            cur_spd = seg.get("avg_speed", 0) or 0
            prev_spd = prev.get("avg_speed", 0) or 0
            # Merge with previous
            _merge_two_segments(prev, seg)
            segments.pop(i)

    # The loop above never reaches index 0, so a leading tiny Work fragment
    # (session lead-in before the first real piece) would survive as a bogus
    # standalone segment. It has no previous neighbour, so absorb it forward
    # into the following segment instead.
    if len(segments) >= 2:
        lead = segments[0]
        if (lead["type"] == "Work"
                and (lead.get("total_timer_time", 0) or 0) < ABSORB_MAX_SEC
                and (lead.get("total_distance", 0) or 0) < ABSORB_MAX_M
                and (lead.get("avg_cadence", 0) or 0) <= ABSORB_MAX_CAD):
            nxt = segments[1]
            # Merging forward: the fragment sits at the START of the merged
            # segment, so the kept segment must inherit its _start_idx.
            _merge_two_segments(nxt, lead)
            if "_start_idx" in lead:
                nxt["_start_idx"] = lead["_start_idx"]
            segments.pop(0)

    # Merge consecutive same-type, BUT don't merge if adjacent Work segments
    # have drastically different paces (sprint vs. light work vs. steady state).
    # Without this guard, reclassified "light work" between sprints gets merged
    # with the sprints, losing the interval structure.
    merged = []
    for seg in segments:
        if merged and seg["type"] == merged[-1]["type"]:
            # Check pace similarity for Work segments
            if seg["type"] == "Work":
                prev_spd = merged[-1].get("avg_speed", 0) or 0
                cur_spd = seg.get("avg_speed", 0) or 0
                if prev_spd > 0.5 and cur_spd > 0.5:
                    ratio = max(prev_spd, cur_spd) / min(prev_spd, cur_spd)
                    # Also check cadence: steady→sprint transitions should stay separate
                    prev_cad = merged[-1].get("avg_cadence", 0) or 0
                    cur_cad = seg.get("avg_cadence", 0) or 0
                    cad_jump = max(prev_cad, cur_cad) > 30 and min(prev_cad, cur_cad) < 25
                    if ratio > 1.3 or cad_jump:  # >30% speed OR cadence spike = different intensity
                        merged.append(seg)
                        continue
            _merge_two_segments(merged[-1], seg)
        else:
            merged.append(seg)

    # Renumber
    for i, seg in enumerate(merged):
        seg["lap_number"] = i + 1

    return merged


def _merge_two_segments(prev, seg):
    """Merge seg into prev, updating metrics in place."""
    prev["total_timer_time"] = (prev.get("total_timer_time") or 0) + (seg.get("total_timer_time") or 0)
    prev["total_distance"] = (prev.get("total_distance") or 0) + (seg.get("total_distance") or 0)
    if prev["total_timer_time"] and prev["total_timer_time"] > 0:
        prev["avg_speed"] = prev["total_distance"] / prev["total_timer_time"]
    prev_hr = prev.get("avg_heart_rate") or 0
    seg_hr = seg.get("avg_heart_rate") or 0
    prev_tt = prev.get("total_timer_time") or 1
    seg_tt = seg.get("total_timer_time") or 0
    if prev_hr and seg_hr:
        prev["avg_heart_rate"] = int(round((prev_hr * (prev_tt - seg_tt) + seg_hr * seg_tt) / prev_tt))
    prev_cad = prev.get("avg_cadence") or 0
    seg_cad = seg.get("avg_cadence") or 0
    if prev_cad and seg_cad:
        prev["avg_cadence"] = int(round((prev_cad * (prev_tt - seg_tt) + seg_cad * seg_tt) / prev_tt))
    # Preserve index range across merges
    if "_start_idx" in prev and "_end_idx" in seg:
        prev["_end_idx"] = seg["_end_idx"]
    elif "_start_idx" not in prev and "_start_idx" in seg:
        prev["_start_idx"] = seg["_start_idx"]
    if "_end_idx" not in prev and "_end_idx" in seg:
        prev["_end_idx"] = seg["_end_idx"]


def _make_compat_chunk(seg_records):
    """Convert preprocessed records into the format create_lap_from_records expects."""
    compat_chunk = []
    for r in seg_records:
        compat_chunk.append({
            "dt": r["dt"],
            "dist": float(r.get("distance", 0) or 0),
            "data": r,
            "speed": r.get("speed_smooth", 0)
        })
    return compat_chunk


def auto_segment(records):
    """
    Wrapper: HR Valley → Ruptures (Pelt) → Manual Time-Based CPD.
    """
    # 1. Preprocess (Smoothed)
    data = preprocess_records(records)
    if not data: return []

    # 2. HR Valley Adaptive (primary)
    print("Using HR Valley adaptive segmentation...")
    adaptive_laps = find_segments_adaptive(data)
    if adaptive_laps and len(adaptive_laps) > 1:
        return adaptive_laps

    # 3. Ruptures (fallback #1)
    if rpt:
        print("HR Valley produced 0-1 segments, falling back to Ruptures (Pelt)...")
        return find_segments_ruptures(data)

    # 4. Manual Time-Based CPD (fallback #2)
    print("Ruptures not available, using manual time-based segmentation...")
    segments = []
    current_segment = [data[0]]
    
    # Parameters
    GAP_THRESH_SEC = 8.0      # New segment if data gap > 5s
    WINDOW_SEC = 15.0         # Look back 15s for trend comparison
    CHANGE_THRESH = 1.5       # Speed divergence threshold
    MIN_SEG_DURATION = 30.0   # Minimum duration to allow a split (unless rest)
    
    for i in range(1, len(data)):
        p = data[i]
        prev_p = data[i-1]
        
        curr_dt = p["dt"]
        prev_dt = prev_p["dt"]
        
        # A. Gap Detection
        time_diff = (curr_dt - prev_dt).total_seconds()
        if time_diff > GAP_THRESH_SEC:
            # Force split due to gap (likely auto-pause or connection loss)
            if current_segment:
                segments.append(current_segment)
            current_segment = [p]
            continue
            
        curr_speed = p["speed_smooth"]
        curr_hr = float(p.get("heart_rate", 0) or 0)
        
        # Calculate stats of current segment so far
        seg_speeds = [x["speed_smooth"] for x in current_segment]
        seg_mean = sum(seg_speeds) / len(seg_speeds)
        
        seg_hrs = [float(x.get("heart_rate", 0) or 0) for x in current_segment if float(x.get("heart_rate", 0) or 0) > 0]
        seg_mean_hr = sum(seg_hrs) / len(seg_hrs) if seg_hrs else 0
        
        # B. Time-Based Local Window
        # Find records within [curr_dt - WINDOW_SEC, curr_dt]
        # Since 'data' is sorted by time, we can look backwards from i
        local_speeds = []
        local_hrs = []
        for j in range(i, -1, -1):
            rec = data[j]
            if (curr_dt - rec["dt"]).total_seconds() > WINDOW_SEC:
                break
            local_speeds.append(rec["speed_smooth"])
            hr_val = float(rec.get("heart_rate", 0) or 0)
            if hr_val > 0: local_hrs.append(hr_val)
            
        if not local_speeds:
            local_mean = curr_speed
        else:
            local_mean = sum(local_speeds) / len(local_speeds)
            
        local_mean_hr = sum(local_hrs) / len(local_hrs) if local_hrs else curr_hr
        
        diff = abs(local_mean - seg_mean)
        
        # C. Split Logic
        is_stop = curr_speed < 1.0 and seg_mean > 2.0
        seg_duration = (current_segment[-1]["dt"] - current_segment[0]["dt"]).total_seconds()
        
        should_split = False
        
        # Check HR Drop
        HR_DROP_THRESH = 10.0
        hr_dropped = False
        if seg_mean_hr > 60 and local_mean_hr > 0:
             if (seg_mean_hr - local_mean_hr) > HR_DROP_THRESH:
                 hr_dropped = True
                 
        if diff > CHANGE_THRESH or hr_dropped:
             if seg_duration > MIN_SEG_DURATION:
                 should_split = True
             elif is_stop and seg_duration > 20:
                 should_split = True
        
        if should_split:
            segments.append(current_segment)
            current_segment = [p]
        else:
            current_segment.append(p)
            
    if current_segment:
        segments.append(current_segment)
        
    laps = []
    for chunk in segments:
        compat_chunk = []
        for r in chunk:
            compat_chunk.append({
                "dt": r["dt"],
                "dist": float(r.get("distance", 0)),
                "data": r, 
                "speed": r["speed_smooth"]
            })
        
        if compat_chunk:
            laps.append(create_lap_from_records(compat_chunk))
        
    # Filter noise
    laps = [l for l in laps if l.get("total_distance", 0) >= 50] # Reduced from 100 to catch shorter intervals
    
    return laps

def calculate_dps(speed_ms, spm):
    """Distance Per Stroke = Speed / (SPM / 60)."""
    if spm <= 0: return 0
    return speed_ms / (spm / 60)

def generate_coach_review(data):
    """
    Generate a basic rule-based coach review using session metrics.
    """
    # Extract Metrics
    metrics = data.get("analysis", {})
    laps = data.get("laps", [])
    session = data.get("session", {})
    
    total_dist = 0
    total_timer_time = 0
    total_elapsed = 0
    cad_prod = 0
    hr_prod = 0
    move_time = 0
    
    for l in laps:
        t = l.get("total_timer_time", 0)
        e = l.get("total_elapsed_time", 0)
        total_dist += l.get("total_distance", 0)
        total_elapsed += e
        
        # Only active laps for avg calc
        if l.get("type", "Work") != "Rest":
             move_time += t
             cad_prod += l.get("avg_cadence", 0) * t
             hr_prod += l.get("avg_heart_rate", 0) * t
             
    dist_km = total_dist / 1000
    avg_rate = int(cad_prod / move_time) if move_time > 0 else 0
    avg_hr = int(hr_prod / move_time) if move_time > 0 else 0
    
    # Construct Review
    lines = []
    lines.append(f"### Training Summary")
    lines.append(f"Total Distance: **{dist_km:.2f}km**, Duration: **{int(total_elapsed//60)} min**.")
    
    # Intensity Check
    if avg_rate < 20:
        intensity = "Low Rate Aerobic (UT2/UT1)"
        advice = "Good rhythm control, suitable for aerobic endurance foundation."
    elif avg_rate < 26:
        intensity = "Mod-High Intensity (AT/TR)"
        advice = "Clear rate increase, maintain technical integrity at higher rates."
    else:
        intensity = "High Intensity / Sprint (AN)"
        advice = "Sprint capacity training, focus on effectiveness per stroke."
        
    lines.append(f"Overall Type: **{intensity}**.")
    
    # HR Check
    if avg_hr > 0:
        lines.append(f"Avg HR: **{avg_hr}bpm**. Evaluate load based on your Max HR.")
    
    lines.append(f"\n> **Coach Advice**: {advice}")
    lines.append(f"> Stay focused and keep building mileage!")

    return "\n".join(lines)

def export_analysis_json(data, input_file_path, max_hr=MAX_HR, resting_hr=RESTING_HR):
    """
    Export structured analysis data to JSON for LLM coach review.
    Returns the path to the exported JSON file.
    """
    # Prepare summary statistics
    laps = data.get("laps", [])
    session = data.get("session", {})
    analysis = data.get("analysis", {})
    
    # Detect if this is indoor rowing (Concept2 ERG)
    sub_sport = session.get("sub_sport", "")
    is_indoor = sub_sport == "indoor_rowing"
    
    # --- INDOOR REST DETECTION ---
    # Concept2 FIT files use the `intensity` field in lap messages to indicate work/rest.
    # Values like 'rest', 'recovery', 'warmup', 'cooldown' indicate non-work intervals.
    # We prioritize this field, falling back to speed heuristic if not available.
    laps_list = data.get("laps", [])

    # Check for "All Rest" anomaly (Common in some C2 logbook exports)
    has_intensity = [l for l in laps_list if l.get("intensity") is not None]
    all_rest_anomaly = False
    if has_intensity:
        non_active_keywords = ["rest", "recovery", "warmup", "cooldown"]
        # If ALL laps with intensity are marked as rest, it's an anomaly.
        if all(str(l.get("intensity")).lower() in non_active_keywords for l in has_intensity):
             print("Detected 'All Rest' anomaly in FIT file. Ignoring intensity fields to enable heuristic detection.")
             all_rest_anomaly = True

    processed_laps = []
    for lap in laps_list:
        is_rest = False
        
        # Method 1: Check FIT intensity field (most accurate)
        intensity = lap.get("intensity")
        if intensity is not None and not all_rest_anomaly:
            # Common FIT intensity values: 'active', 'rest', 'warmup', 'cooldown', 'recovery'
            # Treat non-'active' as rest for interval workouts
            intensity_str = str(intensity).lower()
            if intensity_str in ["rest", "recovery", "warmup", "cooldown"]:
                is_rest = True
            elif intensity_str == "active":
                is_rest = False
            # If intensity is an enum/int, try to interpret:
            # 0=active, 1=rest, 2=warmup, 3=cooldown, 4=recovery (FIT SDK standard)
            elif isinstance(intensity, int):
                is_rest = intensity != 0  # Anything other than 0 (active) is considered rest
        else:
            # Method 2: Check if adaptive algorithm already classified this lap
            existing_type = lap.get("type")
            if existing_type == "Rest":
                # Trust the adaptive algorithm's classification
                is_rest = True
            elif existing_type == "Work" or existing_type == "Active":
                is_rest = False
            else:
                # Fallback: speed heuristic (only when no type is set)
                avg_speed = float(lap.get("avg_speed", 0) or 0)
                if avg_speed < 2.0:  # Slower than 4:10/500m
                    is_rest = True

        if is_rest:
            lap["avg_cadence"] = 0  # Suppress nonsense SPM for rest intervals

        lap["type"] = "Rest" if is_rest else "Work"
        processed_laps.append(lap)
        
    data["laps"] = processed_laps
    # -----------------------------
    
    # --- WORKOUT PHASE DETECTION (Indoor only) ---
    # For indoor rowing (ERG), analyze the entire workout to identify: Warm-up, Main Sets, Cool-down
    # For on-water rowing, skip this - just use Work/Rest from segmentation
    # Strategy:
    #   1. Find the first "Rest" lap - everything before is likely Warm-up
    #   2. Find the last "Work" lap in an interval pattern - everything after is Cool-down
    #   3. The interval section in between is Main Sets
    
    laps = data.get("laps", [])
    num_laps = len(laps)
    
    if is_indoor and num_laps > 0:
        # Find first rest lap index (marks end of warm-up)
        first_rest_idx = None
        for i, lap in enumerate(laps):
            if lap.get("type") == "Rest":
                first_rest_idx = i
                break
        
        # Find last rest lap index (marks end of main sets)
        last_rest_idx = None
        for i in range(num_laps - 1, -1, -1):
            if laps[i].get("type") == "Rest":
                last_rest_idx = i
                break
        
        # Assign phases for indoor rowing
        for i, lap in enumerate(laps):
            if lap.get("type") == "Rest":
                lap["phase"] = "Rest"
            elif first_rest_idx is not None and i < first_rest_idx:
                # Before first rest = Warm-up
                lap["phase"] = "Warm-up"
            elif last_rest_idx is not None and i > last_rest_idx:
                # After last rest = Cool-down
                lap["phase"] = "Cool-down"
            else:
                # Between first and last rest = Main Set (work intervals)
                lap["phase"] = "Main Set"
    else:
        # For on-water rowing, just use the type as-is (no phase detection)
        for lap in laps:
            lap["phase"] = lap.get("type", "Work")
    
    data["laps"] = laps
    # -------------------------------
    
    # Calculate aggregate metrics
    steady_laps = [l for l in laps if l.get("total_distance", 0) > 300 and l.get("avg_speed", 0) > 1.5]
    dps_values = []
    pace_values = []
    cadence_values = []
    
    for l in steady_laps:
        s = l.get("avg_speed", 0)
        r = l.get("avg_cadence", 0)
        if r > 0:
            dps_values.append(s / (r/60))
        if s > 0:
            pace_values.append(500 / s)
        cadence_values.append(r)
    
    # DPS is total distance / total strokes for the same reason pace is
    # distance/time: otherwise a short sharp set outweighs the long steady piece.
    avg_dps = work_dps(laps)
    if avg_dps <= 0 and dps_values:
        avg_dps = sum(dps_values)/len(dps_values)
    # Pace is derived from distance/time so long pieces dominate short sprints;
    # an unweighted mean of per-lap paces would let one 400m surge set the day.
    _wd, _wt, _wspeed = work_aggregate(laps)
    avg_pace = 500 / _wspeed if _wspeed > 0 else 0
    if avg_pace <= 0 and pace_values:
        avg_pace = sum(pace_values)/len(pace_values)
    # Calculate Avg HR (Weighted by active time)
    hr_prod_sum = 0
    active_time_sum = 0
    for l in laps:
        # Check if active
        is_rest = False
        # Use our updated 'type' if available, otherwise heuristics
        if l.get("type") == "Rest": is_rest = True
        
        # Simple heuristic fallback if type not set yet (though it should be)
        if not is_rest:
             dur = l.get("total_timer_time", 0)
             hr = l.get("avg_heart_rate", 0)
             if hr > 0 and dur > 0:
                 hr_prod_sum += hr * dur
                 active_time_sum += dur

    avg_hr_weighted = hr_prod_sum / active_time_sum if active_time_sum > 0 else 0

    # Rating is time-weighted so it stays consistent with the weighted pace and
    # DPS: pace, rate and DPS then satisfy pace = 500 / (rate * DPS).
    avg_cadence = work_cadence(laps)
    if avg_cadence <= 0 and cadence_values:
        avg_cadence = sum(cadence_values)/len(cadence_values)
    
    # Prepare analysis summary
    analysis_summary = {
        "session_info": {
            "total_distance_km": session.get("total_distance", 0) / 1000,
            "total_time_min": session.get("total_elapsed_time", 0) / 60,
            "start_time": session.get("start_time", ""),
            "location": data.get("location_name") or session.get("city") or "Unknown",
            "city": session.get("city", ""),
            "weather": session.get("weather", ""),
            "estimated_current_mps": data.get("estimated_current_mps", 0),
            "current_direction": data.get("current_direction", "")
        },
        "aggregated_metrics": {
            "avg_dps": round(avg_dps, 1),
            "avg_pace_per_500m": round(avg_pace, 1),
            "avg_cadence": round(avg_cadence, 1),
            "avg_heart_rate": int(avg_hr_weighted),
            "num_segments": len(laps),
            "num_long_steady": len([l for l in laps if l.get("total_distance", 0) > 1500])
        },
        "segments": [
            {
                "number": l.get("lap_number", i+1),
                "distance_m": l.get("total_distance", 0),
                "time_sec": l.get("total_timer_time", 0),
                "avg_pace": l.get("avg_500m_split", "N/A"),
                "avg_cadence": l.get("avg_cadence", 0),
                "avg_heart_rate": l.get("avg_heart_rate", 0),
                "min_heart_rate": l.get("min_heart_rate", 0),
                "max_heart_rate": l.get("max_heart_rate", 0),
                "dps": round(l.get("avg_speed", 0) / (l.get("avg_cadence", 0) / 60), 1) if l.get("avg_cadence", 0) > 0 else "N/A",
                "type": l.get("type") or "Unknown",
                "direction": l.get("direction", ""),
                "current_mps": l.get("current_mps", 0)
            }
            for i, l in enumerate(laps)
        ],
        "best_efforts": {
            "best_500m": analysis.get("best_500m", {}),
            "best_1k": analysis.get("best_1k", {}),
            "best_2k": analysis.get("best_2k", {}),
            "best_4k": analysis.get("best_4k", {}),
            "best_10k": analysis.get("best_10k", {})
        },
        "heart_rate_analysis": data.get("heart_rate_analysis", {}),
        # Include Raw Data for Regeneration
        "laps": laps,
        "session": session,
        "processed_records": data.get("processed_records", []),
        "location_name": data.get("location_name")
    }
    

    
    # Determine Prefix (ROW/ERG)
    prefix = "ERG" # Default
    if is_indoor:
        prefix = "ERG"
    else:
        # Check for GPS presence to determine ROW vs ERG/Other
        # We can check session location or fallback to records
        has_gps = False
        if session.get("start_position_lat") and session.get("start_position_long"):
             has_gps = True
        else:
             # Check first few records
             for r in data.get("records", [])[:100]:
                 if r.get("position_lat"):
                     has_gps = True
                     break
        
        if has_gps:
            prefix = "ROW"
        elif "SpdCoach" in input_file_path:
            prefix = "ROW" # SpdCoach implies rowing

    # Determine Timestamp (Local Time UTC+8)
    timestamp_str = session.get("start_time", "")
    ts = "UNKNOWN"
    if timestamp_str:
        try:
            if isinstance(timestamp_str, datetime.datetime):
                dt_utc = timestamp_str
            else:
                dt_utc = datetime.datetime.fromisoformat(str(timestamp_str))
            
            # Convert to Local Time (assuming UTC+8 for consistency with Report)
            dt_local = dt_utc
            ts = dt_local.strftime("%Y%m%d_%H%M")
        except:
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M")
    else:
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M")
    
    output_dir = os.path.dirname(os.path.abspath(input_file_path))
    # os.makedirs(output_dir, exist_ok=True) # Directory of input file must exist
    
    # New Filename Pattern: PREFIX_YYYYMMDD_HHMM.json
    json_path = os.path.join(output_dir, f"{prefix}_{ts}.json")
    
    # Custom encoder for datetime objects
    def json_serializer(obj):
        if isinstance(obj, datetime.datetime):
            return obj.isoformat()
        raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")
    
    with open(json_path, 'w', encoding='utf-8') as f:
        json.dump(analysis_summary, f, indent=2, ensure_ascii=False, default=json_serializer)
    
    return json_path

def generate_build_report(data, output_dir, file_prefix, review_text, xhs_post,
                          title=None, official_time=None, course_distance=None,
                          reported_hr=None):
    """Generate MD report with review and XHS post.

    `title` overrides the default "<sport> | <dist>km Full Analysis" heading and
    switches the summary to second-precision times (used for races, where the
    margin matters and the session may be trimmed to the actual race window).
    """
    s = data.get("session", {}); laps = data.get("laps", [])
    indoor = s.get("sub_sport") == "indoor_rowing"
    tl = "Indoor Rowing" if indoor else "On-Water Rowing"
    mp = os.path.join(output_dir, f"{file_prefix}.md")
    td = sum(float(l.get("total_distance",0)) for l in laps)/1000
    # "Elapsed" should be wall-clock time from start to finish. Summing lap
    # timer times drops the gaps between laps, so prefer the session value.
    tt = float(s.get("total_elapsed_time") or 0) / 60
    if tt <= 0:
        tt = sum(float(l.get("total_timer_time",0)) for l in laps)/60
    cmt=cwd=cps=hrs=0
    for l in laps:
        t=float(l.get("total_timer_time",0))
        if l.get("type","Work")!="Rest":
            cmt+=t; cwd+=float(l.get("total_distance",0))
            cps+=float(l.get("avg_cadence",0))*t
            hrs+=float(l.get("avg_heart_rate",0)or 0)*t
    ac=int(cps/cmt)if cmt>0 else 0; ah=int(hrs/cmt)if cmt>0 else 0
    asp=cwd/cmt if cmt>0 else 0; ap=calculate_split(asp)
    with open(mp, "w") as f:
        heading = title or f"{tl} | {td:.1f}km Full Analysis"
        f.write(f"# {heading}\n\n")
        if s.get("start_time"):
            try:
                dt = datetime.datetime.fromisoformat(str(s.get("start_time")))
                ts = dt.strftime("%Y-%m-%d %H:%M:%S")
                f.write(f"* **Date**: {ts}\n")
            except: pass
        ln = data.get("location_name")
        if ln: f.write(f"* **Location**: {ln}\n\n")
        f.write("## Summary\n\n")
        def _hms(sec, decimals=0):
            # Race mode keeps two decimals so the figure matches the official
            # result exactly (58:45.54) instead of rounding up to 58:46.
            if decimals:
                scale = 10 ** decimals
                total = round(sec * scale)
                h, rem = divmod(total, 3600 * scale)
                m, rem2 = divmod(rem, 60 * scale)
                s2, frac = divmod(rem2, scale)
                return (f"{h}:{m:02d}:{s2:02d}.{frac:0{decimals}d}" if h
                        else f"{m}:{s2:02d}.{frac:0{decimals}d}")
            total = int(round(sec))
            h, rem = divmod(total, 3600)
            m, s2 = divmod(rem, 60)
            return f"{h}:{m:02d}:{s2:02d}" if h else f"{m}:{s2:02d}"

        f.write(f"*   **Work Distance**: {cwd/1000:.2f} km\n")
        if title:  # race mode: seconds matter
            # whole seconds: the hundredths belong on the Official Time line
            f.write(f"*   **Total Time (Elapsed)**: {tt:.1f} min ({_hms(int(tt*60))})\n")
            f.write(f"*   **Moving Time**: {cmt/60:.1f} min ({_hms(cmt)})\n")
        else:
            f.write(f"*   **Total Time (Elapsed)**: {tt:.1f} min\n")
            f.write(f"*   **Moving Time**: {cmt/60:.1f} min\n")
        f.write(f"*   **Avg Pace**: {ap} /500m\n")
        f.write(f"*   **Avg Rate**: {ac} spm\n")
        if ah > 0:
            f.write(f"*   **Avg HR**: {ah} bpm\n")
        elif reported_hr:
            f.write(f"*   **Avg HR**: {reported_hr} bpm (reported, no strap)\n")
        else:
            f.write(f"*   **Avg HR**: - (no strap)\n")
        cond = " · ".join(x for x in [s.get("weather"), s.get("wind")] if x)
        if title and cond:
            f.write(f"*   **Conditions**: {cond}\n")
        if official_time:
            f.write(f"*   **Official Time**: {official_time}\n")
            if course_distance:
                def _to_sec(txt):
                    parts = [float(x) for x in str(txt).replace(",", ".").split(":")]
                    sec = 0.0
                    for x in parts:
                        sec = sec * 60 + x
                    return sec
                os_sec = _to_sec(official_time)
                if os_sec > 0 and course_distance > 0:
                    op = 500 * os_sec / float(course_distance)
                    f.write(f"*   **Official Pace**: {int(op//60)}:{op%60:04.1f} /500m"
                            f" ({float(course_distance)/1000:.2f} km course)\n")
        f.write("\n---\n")
        f.write("## Pacing Chart\n\n")
        f.write(f"![Chart]({file_prefix}.png)\n")
        f.write("\n---\n")
        f.write("## Full Segments\n\n")
        f.write("| # | Time | Distance | Pace/500m | SPM | HR | \u2193\u2191 | DPS | Type |\n")
        f.write("| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |\n")
        for i, lap in enumerate(laps):
            n = lap.get("lap_number", i+1)
            ds = float(lap.get("total_timer_time", 0))
            m = int(ds // 60); s = int(ds % 60)
            dur = f"{m}:{s:02d}"
            if ds >= 3600:
                h = int(ds // 3600)
                m = int((ds % 3600) // 60)
                dur = f"{h}:{m:02d}:{s:02d}"
            dst = float(lap.get("total_distance", 0))
            dd = f"{int(round(dst))}m"
            pc = lap.get("avg_500m_split", "-")
            cd = float(lap.get("avg_cadence", 0) or 0)
            cs = str(int(cd)) if cd > 0 else "-"
            hrv = float(lap.get("avg_heart_rate", 0) or 0)
            hs = str(int(hrv)) if hrv > 0 else "-"
            spd = float(lap.get("avg_speed", 0))
            dp = calculate_dps(spd, cd) if cd > 0 else 0
            dss = f"{dp:.1f}m" if dp > 0 else "-"
            ir = lap.get("type") == "Rest"
            _labels = (data.get("session") or {}).get("segment_labels") or {}
            _custom = _labels.get(str(lap.get("lap_number") or (i + 1)))
            if _custom:
                # A drill block: keep the numeric columns but name the exercise,
                # otherwise a Leg Only set reads as a mysteriously short stroke.
                nt = _custom
                if ir:
                    hn = lap.get("min_heart_rate") or hrv
                    he = f"\u2193{int(hn)}" if hn > 0 else "-"
                    cs = "-"; dss = "-"
                else:
                    hx = lap.get("max_heart_rate") or hrv
                    he = f"\u2191{int(hx)}" if hx > 0 else "-"
            elif ir:
                nt = (data.get("session") or {}).get("rest_label") or "Rest"
                hn = lap.get("min_heart_rate") or hrv
                he = f"\u2193{int(hn)}" if hn > 0 else "-"
                cs = "-"; dss = "-"
            else:
                nt = classify_training_zone(hrv, cd)
                hx = lap.get("max_heart_rate") or hrv
                he = f"\u2191{int(hx)}" if hx > 0 else "-"
            rw = f"| {n} | {dur} | {dd} | {pc} | {cs} | {hs} | {he} | {dss} | {nt} |"
            f.write(rw + "\n")
        f.write("\n---\n")
        if not indoor:
            f.write("## Best Efforts\n\n")
            an = data.get("analysis", {})
            for k, name in [("best_500m","500m"),("best_1k","1000m"),("best_2k","2000m"),("best_4k","4000m"),("best_10k","10000m")]:
                be = an.get(k)
                if be: f.write(f"*   **Fastest {name}**: `{be.get('pace', '-')}` ({be.get('time', '-')})\n")
            if not any(an.get(k) for k,_ in [("best_500m",""),("best_1k",""),("best_2k",""),("best_4k",""),("best_10k","")]):
                f.write("Insufficient data for best efforts.\n")
            f.write("\n---\n")
        f.write("## Coach Review\n\n")
        f.write(review_text + "\n\n")
        if xhs_post:
            f.write("---\n")
            f.write("## Social Media Post\n\n")
            # Markdown joins consecutive lines inside a paragraph, so the post
            # rendered as one long line. Two trailing spaces are a hard break:
            # each line keeps its own row in every viewer, and the text still
            # copies out cleanly.
            for line in xhs_post.splitlines():
                text = line.rstrip()
                f.write((text + "  " if text else "") + "\n")
    return mp

def _make_single_chart(df, chart_type, laps=None, best_efforts=None, dark_mode=False):
    fig, ax = plt.subplots(figsize=(12, 3), dpi=200)
    ax.set_facecolor("#f8f9fa")
    ax.grid(False)
    fig.patch.set_facecolor("#f8f9fa")
    # Show Y-axis with labels, left spine as visual boundary
    ax.spines["left"].set_visible(True)
    ax.spines["left"].set_color("#cccccc")
    ax.spines["right"].set_visible(False)
    ax.spines["top"].set_visible(False)
    ax.spines["bottom"].set_visible(True)
    ax.spines["bottom"].set_color("#999999")
    ax.tick_params(axis="y", which="both", labelsize=8, colors="#666666")
    ax.tick_params(axis="x", colors="#666666")
    if chart_type == "hr":
        ax.set_xlabel("Distance (m)", color="#555555", fontsize=10)
        ax.tick_params(axis="x", colors="#555555", labelsize=9)
        plt.subplots_adjust(top=0.99, bottom=0.18, right=0.99, left=0.07)
    else:
        ax.set_xlabel("")
        ax.tick_params(axis="x", colors="#666666", length=0, labelbottom=False)
        plt.subplots_adjust(top=0.99, bottom=0.01, right=0.99, left=0.07)
    if chart_type == "pace":
        color = "#1f77b4"
        valid = df[df["pace_smooth"] > 0]
        ax.plot(valid["distance"], valid["pace_smooth"], color=color, linewidth=1.5)
        ax.invert_yaxis()
        ax.set_ylim(360, 80)  # Lock Y-axis: 6:00 to 1:20 (faster on top)
        import matplotlib.ticker as ticker
        def fmt_pace(x, pos):
            if np.isnan(x): return ""
            m=int(x//60); s=int(x%60); return f"{m}:{s:02d}"
        ax.yaxis.set_major_formatter(ticker.FuncFormatter(fmt_pace))
        # Average pace lines for each non-rest segment
        if laps:
            for lap in laps:
                if lap.get("type") == "Rest": continue
                avg_spd = float(lap.get("avg_speed", 0))
                if avg_spd <= 0.5: continue
                avg_pace_s = 500 / avg_spd
                s_ts = lap.get("start_time")
                dur = float(lap.get("total_timer_time", 0))
                if not s_ts or dur <= 10: continue
                try:
                    s_dt = datetime.datetime.fromisoformat(str(s_ts)) if isinstance(s_ts, str) else s_ts
                    if s_dt < df["time"].min() or s_dt > df["time"].max(): continue
                    idx = (df["time"] - s_dt).abs().idxmin()
                    sd = df.loc[idx, "distance"]
                    e_dt = s_dt + datetime.timedelta(seconds=dur)
                    if e_dt > df["time"].max(): e_dt = df["time"].max()
                    idx_e = (df["time"] - e_dt).abs().idxmin()
                    ed = df.loc[idx_e, "distance"]
                    ax.hlines(y=avg_pace_s, xmin=sd, xmax=ed, colors="#1a5276", linestyles="dashed",
                             linewidth=1.8, alpha=0.7)
                    # Label with pace value at right edge of segment
                    mid_d = (sd + ed) / 2
                    pace_label = f"{int(avg_pace_s//60)}:{int(avg_pace_s%60):02d}"
                    ax.text(mid_d, avg_pace_s - 2, pace_label, color="#1a5276", fontsize=9,
                           fontweight="bold", ha="center", va="bottom", alpha=0.9,
                           bbox=dict(facecolor="white", alpha=0.5, edgecolor="none", pad=1))
                except: pass
    elif chart_type == "spm":
        color = "#ff7f0e"
        spm_df = df[df["cad_smooth"] > 0]
        ax.plot(spm_df["distance"], spm_df["cad_smooth"], color=color, linewidth=1.5)
    elif chart_type == "hr":
        color = "#d62728"
        hr_df = df[df["hr_smooth"] > 0]
        ax.plot(hr_df["distance"], hr_df["hr_smooth"], color=color, linewidth=1.5)

    # Segment markers
    if laps:
        trans = ax.get_xaxis_transform()
        for i, lap in enumerate(laps):
            is_rest = lap.get("type") == "Rest"
            s_ts = lap.get("start_time")
            dur = float(lap.get("total_timer_time", 0))
            if not s_ts or dur <= 10: continue
            try:
                s_dt = datetime.datetime.fromisoformat(str(s_ts)) if isinstance(s_ts, str) else s_ts
                if s_dt < df["time"].min() or s_dt > df["time"].max(): continue
                idx = (df["time"] - s_dt).abs().idxmin()
                start_dist = df.loc[idx, "distance"]
                e_dt = s_dt + datetime.timedelta(seconds=dur)
                if e_dt > df["time"].max(): e_dt = df["time"].max()
                idx_e = (df["time"] - e_dt).abs().idxmin()
                end_dist = df.loc[idx_e, "distance"]
                marker_c = "#999999" if is_rest else "#777777"
                ax.axvline(x=start_dist, color=marker_c, linestyle="--", linewidth=1.0, alpha=0.6)
                ax.axvline(x=end_dist, color=marker_c, linestyle="--", linewidth=1.0, alpha=0.6)
                if not is_rest and (end_dist - start_dist) > 50 and chart_type == "pace":
                    mid = (start_dist + end_dist) / 2
                    ax.text(mid, 0.99, str(i+1), transform=trans, ha="center", va="top",
                           fontsize=11, fontweight="bold", color="#444444")
            except: pass

    # Best effort bars (pace chart only)
    if chart_type == "pace" and best_efforts:
        layout = {"best_500m": ("red", "500m", 0.36), "best_1k": ("green", "1k", 0.28),
                  "best_2k": ("blue", "2k", 0.20), "best_4k": ("purple", "4k", 0.12),
                  "best_10k": ("orange", "10k", 0.04)}
        trans = ax.get_xaxis_transform()
        for key, (ec, label, y_pos) in layout.items():
            eff = best_efforts.get(key) or {}
            if not eff.get("start_time"): continue
            try:
                s_dt = datetime.datetime.fromisoformat(str(eff["start_time"]))
                if s_dt < df["time"].min() or s_dt > df["time"].max(): continue
                idx = (df["time"] - s_dt).abs().idxmin()
                sd = df.loc[idx, "distance"]
                ed = sd + eff.get("distance", 0)
                ax.plot([sd, ed], [y_pos, y_pos], color=ec, linewidth=3, transform=trans, solid_capstyle="butt", alpha=0.7)
                mid_d = (sd + ed) / 2
                ax.text(mid_d, y_pos + 0.02, f"{label}: {eff.get('pace','')}", color=ec,
                       fontsize=10, fontweight="bold", ha="center", va="bottom", transform=trans)
            except: pass

    buf = io.BytesIO()
    plt.savefig(buf, format="png")
    plt.close()
    buf.seek(0)
    return buf

def generate_pacing_chart(data, output_dir, file_prefix, dark_mode=False, chart_type=None):
    """
    Generate a Pace & Cadence chart using Matplotlib.
    If dark_mode=True, use dark background for XHS/暗色主题.
    """
    if not MATPLOTLIB_AVAILABLE:
        print("Warning: matplotlib/pandas not installed. Skipping chart generation.")
        return None

    records = data.get("processed_records") # Use Strategy C cleaned data
    if not records:
         records = data.get("records", []) # Fallback

    if not records:
        return None

    # Prepare DataFrame
    df_data = []
    start_time = None
    
    for r in records:
        # Strategy C data has 'dt' (datetime) and 'speed_smooth', 'cadence_smooth'
        # Fallback raw data has 'timestamp' (str or dt), 'speed', 'cadence'
        
        dt = r.get("dt")
        if not dt:
             ts = r.get("timestamp")
             if ts:
                 if isinstance(ts, str):
                    dt = datetime.datetime.fromisoformat(ts)
                 else:
                    dt = ts
        
        dist = r.get("distance")
        
        # Prefer smoothed values if available
        speed = r.get("speed_smooth", r.get("speed"))
        cad = r.get("cadence_smooth", r.get("cadence"))
        hr = r.get("heart_rate_smooth", r.get("heart_rate"))
        
        if not dt or dist is None: continue
            
        if start_time is None: start_time = dt
        
        # Calculate Pace (min/500m)
        pace_sec = 0
        if speed and speed > 0.5: # Lower threshold to catch slow drills
             pace_sec = 500 / speed
        else:
             pace_sec = None
             
        df_data.append({
            "time": dt,
            "elapsed": (dt - start_time).total_seconds(),
            "distance": dist,
            "pace_sec": pace_sec,
            "cadence": cad if cad and cad > 0 else None,
            "heart_rate": hr if hr and hr > 0 else None
        })
        
    df = pd.DataFrame(df_data)

    # [NEW] Filter out Rest Interval Data
    # User requested a "straight line" connection rather than analyzing rest data.
    # Exclude records that fall within Rest laps.
    laps = data.get("laps", [])
    
    # [NEW] Prepare Rest Mask for specific plots
    # User requested "straight line" connection for SPM ONLY.
    # We will exclude rest data points from the SPM series so Matplotlib interpolates across the gap.
    is_rest_mask = pd.Series([False] * len(df))
    if not df.empty and "time" in df.columns:
        rest_ranges = []
        for lap in laps:
            is_rest = False
            if lap.get("type") == "Rest": is_rest = True
            
            if is_rest and lap.get("start_time"):
                try:
                    s = datetime.datetime.fromisoformat(str(lap.get("start_time")))
                    dur = float(lap.get("total_timer_time", 0))
                    e = s + datetime.timedelta(seconds=dur)
                    rest_ranges.append((s, e))
                except:
                    pass
        
        if rest_ranges:
            def is_in_rest(dt_val):
                if not dt_val: return False
                for s, e in rest_ranges:
                     if s <= dt_val < e:
                        return True
                return False
            is_rest_mask = df["time"].apply(is_in_rest)
            
    # Calculate smooth columns (Global, for Pace/HR which show all data)
    df["pace_smooth"] = df["pace_sec"]
    df["cad_smooth"] = df["cadence"]
    df["hr_smooth"] = df["heart_rate"]

    # Individual chart mode: single metric only
    if chart_type:
        return _make_single_chart(df, chart_type, data.get("laps"), data.get("analysis", {}), dark_mode)

    # Create Plot
    fig, ax1 = plt.subplots(figsize=(12, 7), dpi=150)
    
    # Style
    if dark_mode:
        # Clean light-background chart for XHS — no spines, ticks, or labels
        ax1.set_facecolor('#f8f9fa')
        for spine in ax1.spines.values():
            spine.set_visible(False)
        ax1.grid(False)
        fig.patch.set_facecolor('#f8f9fa')
    else:
        plt.style.use('seaborn-v0_8-whitegrid')
        ax1.set_facecolor('#f8f9fa')

    # Add Summary Text Box
    session = data.get("session", {})
    laps = data.get("laps", [])

    # Recalculate Totals from Laps (Trust our segmentation)
    if laps:
        calc_total_dist = sum([float(l.get("total_distance", 0)) for l in laps])
        calc_total_time = sum([float(l.get("total_timer_time", 0)) for l in laps])
        
        # Calculate Weighted Averages
        cad_sum = 0
        hr_sum = 0
        for l in laps:
            t = float(l.get("total_timer_time", 0))
            cad_sum += float(l.get("avg_cadence", 0)) * t
            hr_sum += float(l.get("avg_heart_rate", 0) or 0) * t
            
        avg_cad_val = cad_sum / calc_total_time if calc_total_time > 0 else 0
        avg_hr_val = hr_sum / calc_total_time if calc_total_time > 0 else 0
        avg_speed_val = calc_total_dist / calc_total_time if calc_total_time > 0 else 0
        
        total_dist = calc_total_dist / 1000
        total_time = calc_total_time / 60
        avg_pace = calculate_split(avg_speed_val)
        avg_cad = int(avg_cad_val)
        avg_hr = int(avg_hr_val)
    else:
        # Fallback to session or DF
        total_dist = session.get("total_distance", 0) / 1000
        total_time = session.get("total_timer_time", 0) / 60
        avg_speed_sess = session.get("avg_speed", 0)
        avg_cad_sess = session.get("avg_cadence", 0)
        avg_hr_sess = session.get("avg_heart_rate", 0)
        
        avg_pace = calculate_split(avg_speed_sess)
        avg_cad = int(avg_cad_sess) if not np.isnan(avg_cad_sess) else 0
        avg_hr = int(avg_hr_sess) if avg_hr_sess and not np.isnan(avg_hr_sess) else 0
    
    if dark_mode:
        plt.subplots_adjust(top=0.99, bottom=0.08, right=0.99, left=0.01)
    else:
        plt.subplots_adjust(top=0.98, bottom=0.15, right=0.85)
    
    # Plot Split (Pace) on Left Y-axis
    color = '#1f77b4' # Blue
    if dark_mode:
        ax1.set_xlabel('Distance (m)', color='#666666')
        ax1.set_ylabel('')
        ax1.tick_params(axis='y', which='both', length=0, labelleft=False)
        ax1.tick_params(axis='x', colors='#666666')
    else:
        label_color = '#333333'
        ax1.set_xlabel('Distance (m)', color=label_color)
        ax1.set_ylabel('Pace (min/500m)', color=color)
        ax1.tick_params(axis='y', labelcolor=color)

    # Invert Y axis for pace (lower is faster) and handle format
    # Only plot where we have valid pace
    valid_pace = df[df["pace_smooth"] > 0]
    ax1.plot(valid_pace["distance"], valid_pace["pace_smooth"], color=color, linewidth=1.5, label="Pace")

    if not dark_mode:
        # Format Y ticks as mm:ss
        def time_ticks(x, pos):
            if np.isnan(x): return ""
            m = int(x // 60)
            s = int(x % 60)
            return f"{m}:{s:02}"

        import matplotlib.ticker as ticker
        ax1.yaxis.set_major_formatter(ticker.FuncFormatter(time_ticks))

    ax1.invert_yaxis() # Faster pace (lower time) on top
    
    # Plot Cadence on Right Y-axis
    ax2 = ax1.twinx()  
    color2 = '#ff7f0e' # Orange
    if dark_mode:
        ax2.set_ylabel('')
        ax2.set_yticks([])
        ax2.tick_params(axis='y', which='both', length=0, labelleft=False, labelright=False)
    else:
        ax2.set_ylabel('Cadence (spm)', color=color2)
        ax2.tick_params(axis='y', labelcolor=color2)
    # Filter SPM Data: Remove Rest Intervals to enable Straight Line Connection
    spm_df = df[~is_rest_mask]
    ax2.plot(spm_df["distance"], spm_df["cad_smooth"], color=color2, linewidth=1.5, alpha=0.7, label="Cadence")
    ax2.grid(False) # Turn off grid for second axis to avoid clutter

    # Plot Heart Rate on 3rd Y-axis (Right, Offset)
    if df["hr_smooth"].max() > 0:
        ax3 = ax1.twinx()
        color3 = '#d62728' # Red
        ax3.spines["right"].set_position(("axes", 1.08)) # Offset by 8% of width
        if dark_mode:
            ax3.set_ylabel('')
            ax3.set_yticks([])
            ax3.tick_params(axis='y', which='both', length=0, labelleft=False, labelright=False)
        else:
            ax3.set_ylabel('Heart Rate (bpm)', color=color3)
            ax3.tick_params(axis='y', labelcolor=color3)
        ax3.plot(df["distance"], df["hr_smooth"], color=color3, linewidth=1.5, alpha=0.7, label="Heart Rate")
        ax3.grid(False)
    
    # Create Title with Metrics
    # Date formatting
    date_str = ""
    start_ts = session.get("start_time")
    if start_ts:
        try:
            if isinstance(start_ts, str):
                dt_obj = datetime.datetime.fromisoformat(start_ts)
            else:
                dt_obj = start_ts
            # Localize UTC+8
            dt_local = dt_obj
            date_str = dt_local.strftime("%Y-%m-%d %H:%M")
        except:
            pass

    # Format Title
    title_parts = []
    if date_str: title_parts.append(date_str)
    if total_dist > 0: title_parts.append(f"{total_dist:.2f} km")
    if total_time > 0: title_parts.append(_fmt_dur_min(total_time))
    title_parts.append(f"{avg_pace} /500m")
    title_parts.append(f"{avg_cad if avg_cad > 0 else '-'} spm")
    title_parts.append(f"{avg_hr if avg_hr > 0 else '-'} bpm")
    
    title_str = " | ".join(title_parts)
    
    if not dark_mode:
        plt.title(title_str, pad=20, fontsize=18, fontweight='bold', color='#333333')
    
    # fig.tight_layout() # tight_layout often breaks with offset spines, handled by subplots_adjust  
    
    # [NEW] Plot Segment Markers
    # Add vertical lines and labels for Work Segments
    # Use axes transform for placing labels at fixed height
    trans_markers = ax1.get_xaxis_transform()
    
    # Use enumerate to get exact index matching the table (1-based)
    for i, lap in enumerate(laps):
        is_rest = False
        if lap.get("type") == "Rest": is_rest = True
        
        # Only label Work laps
        if not is_rest:
             s_ts = lap.get("start_time")
             dur = float(lap.get("total_timer_time", 0))
             
             if s_ts and dur > 10: # Avoid tiny ghost laps
                 try:
                    if isinstance(s_ts, str):
                        s_dt = datetime.datetime.fromisoformat(s_ts)
                    else:
                        s_dt = s_ts
                    
                    # Find start distance in DF
                    if not df.empty and s_dt >= df["time"].min() and s_dt <= df["time"].max():
                         idx = (df["time"] - s_dt).abs().idxmin()
                         start_dist_val = df.loc[idx, "distance"]
                         
                         # End distance via duration
                         e_dt = s_dt + datetime.timedelta(seconds=dur)
                         # Clamp to max time (allow small buffer?)
                         if e_dt > df["time"].max(): e_dt = df["time"].max()
                         
                         idx_e = (df["time"] - e_dt).abs().idxmin()
                         end_dist_val = df.loc[idx_e, "distance"]
                         
                         # Draw Vertical Start Line (Gray Dashed)
                         # Segment marker colors adapt to theme
                         marker_color = '#5bc0be' if dark_mode else '#888888'
                         marker_alpha = 0.35 if dark_mode else 0.5
                         ax1.axvline(x=start_dist_val, color=marker_color, linestyle='--', linewidth=0.8, alpha=marker_alpha)
                         ax1.axvline(x=end_dist_val, color=marker_color, linestyle='--', linewidth=0.8, alpha=marker_alpha)

                         # Add Label (Segment Number) centered in the segment
                         mid = (start_dist_val + end_dist_val) / 2
                         
                         # Only label if segment has significant length (e.g. > 50m) to avoid clutter
                         if (end_dist_val - start_dist_val) > 50:
                             # Label uses exact table index: i+1
                             txt_color = '#444444'
                             ax1.text(mid, 0.99, str(i + 1),
                                      transform=trans_markers,
                                      ha='center', va='top',
                                      fontsize=12, fontweight='bold',
                                      color=txt_color)
                 except Exception as e:
                     pass

    # Check if indoor
    is_indoor = False
    if session.get("sub_sport") == "indoor_rowing":
        is_indoor = True
        
    colors = {}
    # Plot Best Efforts (Only for On-Water/Outdoor)
    # Plot Best Efforts (Only for On-Water/Outdoor)
    if not is_indoor:
        best_efforts = data.get("analysis", {})
        
        # Define Staggered Layout (Y-axis in Axes coordinates 0-1)
        # Increased spacing to avoid label overlap
        # Order: 500m (Top), 1k, 2k, 4k (Bottom)
        
        layout_config = {
            "best_500m": {"color": "red", "label": "500m", "y_pos": 0.36},
            "best_1k": {"color": "green", "label": "1k", "y_pos": 0.28},
            "best_2k": {"color": "blue", "label": "2k", "y_pos": 0.20},
            "best_4k": {"color": "purple", "label": "4k", "y_pos": 0.12},
            "best_10k": {"color": "orange", "label": "10k", "y_pos": 0.04}
        }

        
        # We need to map distance (X) to layout
        # Using ax1.plot with transform=ax1.get_xaxis_transform() allows:
        # X in Data coords, Y in Axes coords (0-1)
        trans = ax1.get_xaxis_transform()
    
        for key, info in layout_config.items():
            effort = best_efforts.get(key)
            if effort and effort.get("start_time"):
                start_str = effort["start_time"]
                eff_dist = effort.get("distance", 0)
                
                # Find start distance in dataframe
                try:
                    start_dt = datetime.datetime.fromisoformat(start_str)
                    
                    if start_dt >= df["time"].min() and start_dt <= df["time"].max():
                         idx = (df["time"] - start_dt).abs().idxmin()
                         start_dist_val = df.loc[idx, "distance"]
                         end_dist_val = start_dist_val + eff_dist
                         
                         y_val = info["y_pos"]
                         color = info["color"]
                         
                         # Draw Bar (Line)
                         ax1.plot([start_dist_val, end_dist_val], [y_val, y_val], 
                                  color=color, linewidth=4, transform=trans, 
                                  solid_capstyle='butt', alpha=0.8)
                         
                         # Add Label
                         mid_dist = (start_dist_val + end_dist_val) / 2
                         pace_str = effort.get("pace", "")
                         label_text = f"{info['label']}: {pace_str}"
                         
                         # Place label slightly above line
                         ax1.text(mid_dist, y_val + 0.015, label_text, 
                                  color=color, fontsize=12, fontweight='bold', ha='center', va='bottom',
                                  transform=trans)

                except Exception:
                    pass


    # Save to buffer
    buf = io.BytesIO()
    plt.savefig(buf, format='png')
    plt.close()
    buf.seek(0)
    
    return buf

def generate_share_image(data, chart_buffer, review_text, output_dir, file_prefix, custom_title=None):
    """
    Generate a social-media ready 'long screenshot' image.
    Vertical layout: Header -> Metrics Grid -> Chart -> Segments -> Coach Review
    """
    if not PIL_AVAILABLE:
        print("Warning: Pillow not installed. Skipping share image generation.")
        return None

    # Load Chart from Buffer
    chart_img = None
    if chart_buffer:
        try:
             chart_img = Image.open(chart_buffer)
        except Exception as e:
             print(f"Error loading chart from buffer: {e}")

    # --- CONFIG ---
    img_width = 1200  # Increased for Chinese text which is wider
    bg_color = "#FFFFFF"
    text_color = "#333333"
    accent_color = "#1f77b4" # Blue
    
    # Font Logic: Try multiple known Chinese fonts on macOS
    font_candidates = [
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc",
        "/Library/Fonts/Arial Unicode.ttf",
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"
    ]
    
    font_path = None
    for fp in font_candidates:
        if os.path.exists(fp):
            font_path = fp
            break
            
    if not font_path:
        font_path = "/System/Library/Fonts/Supplemental/Arial.ttf" # Final fallback
    
    try:
        font_title = ImageFont.truetype(font_path, 48)
        font_header = ImageFont.truetype(font_path, 36)
        font_body = ImageFont.truetype(font_path, 28)
        font_small = ImageFont.truetype(font_path, 24)
        font_metric_val = ImageFont.truetype(font_path, 64)
        font_metric_lbl = ImageFont.truetype(font_path, 24)
    except Exception as e:
        print(f"Warning: Failed to load font {font_path}: {e}")
        # Fallback to default if load fails
        font_title = ImageFont.load_default()
        font_header = ImageFont.load_default()
        font_body = ImageFont.load_default()
        font_small = ImageFont.load_default()
        font_metric_val = ImageFont.load_default()
        font_metric_lbl = ImageFont.load_default()

    padding = 40
    current_y = 60
    
    # 1. Canvas Calculation (Dynamic Height)
    # We'll draw on a temp canvas to measure or just estimate and resize?
    # Easier to build list of "blocks" then assemble, or just estimated height.
    # Let's estimate: 
    # Header (150) + Grid (250) + Chart (600) + Table (Header 50 + Rows * 40) + Review (Variable)
    
    # Let's start with a large canvas and crop later? Or grow?
    # Pillow doesn't support growing easily.
    # Let's Calculate Table Height
    laps = data.get("laps", [])
    table_height = 80 + len(laps) * 50
    
    # Approximate Review Height
    # We haven't generated review yet, but we can wrap text.
    # Let's assume max 1000px for review for now, we will crop or paste.
    
    # Ideally we draw to separate images and stack them.
    blocks = []
    
    # BLOCK 1: HEADER
    # Title, Date, Location
    session = data.get("session", {})
    blk_header = Image.new("RGB", (img_width, 250), bg_color)
    # d = ImageDraw.Draw(blk_header) # Replaced by Pilmoji
    
    # Detect Sport Type from GPS
    has_gps = False
    records = data.get("records", [])
    for r in records:
        if r.get("position_lat") or r.get("start_position_lat"):
            has_gps = True
            break
            
    if custom_title:
        title = custom_title
    else:
        sport_label = "On-Water Rowing" if has_gps else "Indoor Rowing"
        title = f"🚣‍♀️ {sport_label}"
    # Date
    date_str = "Unknown Date"
    ts = session.get("start_time")
    if ts:
        try:
           dt = datetime.datetime.fromisoformat(str(ts))
           date_str = dt.strftime("%Y.%m.%d %H:%M")
           title = f"{dt.strftime('%m/%d')} {title}"
        except: pass
    
    # Location
    loc = data.get("location_name", "") 
    
    with Pilmoji(blk_header) as pilmoji:
        pilmoji.text((padding, 40), title, font=font_title, fill=text_color)
        
        # Build subtitle
        sub_text = f"📅 {date_str}"
        if loc:
             sub_text += f"   📍 {loc}"
             
        pilmoji.text((padding, 110), sub_text, font=font_small, fill="#666666")
        
    # Draw decorative line (Standard ImageDraw is fine for lines, or Pilmoji exposes it?)
    # Pilmoji wraps ImageDraw, but let's use standard draw for shapes if needed, or just create a fresh draw for non-text.
    # Actually Pilmoji.text() is the main addition. For lines, we can still use ImageDraw.
    d_lines = ImageDraw.Draw(blk_header)
    d_lines.line([(padding, 160), (100, 160)], fill=accent_color, width=6)
    
    blocks.append(blk_header)
    
    # BLOCK 2: METRICS GRID
    # 3x2 Grid: 6 items
    blk_grid = Image.new("RGB", (img_width, 300), bg_color)
    d = ImageDraw.Draw(blk_grid)
    
    # Recalculate metrics from Laps (Trust our segmentation over Fit Header)
    total_dist = 0
    total_time = 0 # Moving time
    total_elapsed = 0 # Elapsed time
    total_time = 0
    accum_pace = 0
    accum_cad = 0
    
    # We use simple average for cadence, volume weighted for speed?
    # Actually, Total Dist / Total Time is best for Avg Speed.
    count = 0
    cad_sum = 0
    hr_sum = 0
    
    for l in laps:
        d_val = float(l.get("total_distance", 0))
        t_val = float(l.get("total_timer_time", 0))
        e_val = float(l.get("total_elapsed_time", 0))
        c_val = float(l.get("avg_cadence", 0))
        h_val = float(l.get("avg_heart_rate", 0) or 0)
        
        total_dist += d_val
        total_elapsed += e_val
        
        # Only add to Move Time if NOT Rest
        # Note: "Work" or None are considered active for safety
        is_work = l.get("type", "Work") != "Rest"
        
        if is_work:
             total_time += t_val
             # Use a new variable for work distance calculation if needed for pace, 
             # but to keep it simple and consistent with markdown, let's track work distance separately if we want to show IT, 
             # or just use it for pace. 
             # Markdown uses work_dist for pace.
             
        if c_val > 0 and is_work:
            cad_sum += (c_val * t_val) # Time-weighted cadence
        if h_val > 0 and is_work:
            hr_sum += (h_val * t_val)
    
    # Calculate Work Distance for Pace
    work_dist = sum([l.get("total_distance", 0) for l in laps if l.get("type", "Work") != "Rest"])

    # Update displayed distance to Work Distance to be consistent with metrics? 
    # User complained about Pace. Pace = Work Dist / Work Time.
    # If we show Total Dist but use Work Dist for Pace, it might be confusing. 
    # Given the previous request "work distance is not precisely correct", I should show Work Distance here too.
    dist_km = work_dist / 1000 
    
    time_min = total_time / 60
    
    avg_spd = work_dist / total_time if total_time > 0 else 0
    avg_pace = calculate_split(avg_spd)
    
    avg_rate = 0
    if total_time > 0:
        avg_rate = int(cad_sum / total_time)
        
    avg_hr = 0
    if total_time > 0:
        avg_hr = int(hr_sum / total_time)
    
    elapsed_min = total_elapsed / 60

    metrics = [
        ("Work Dist (km)", f"{dist_km:.2f}"),
        ("Elapsed Time (min)", f"{elapsed_min:.1f}"),
        ("Move Time (min)", f"{time_min:.1f}"),
        ("Avg Pace /500m", f"{avg_pace}"),
        ("Avg Rate (spm)", f"{avg_rate}" if avg_rate > 0 else "-"),
        ("Avg HR (bpm)", f"{avg_hr}" if avg_hr > 0 else "-")
    ]
    
    col_w = (img_width - 2*padding) / 3
    row_h = 120
    
    with Pilmoji(blk_grid) as pilmoji:
        for i, (lbl, val) in enumerate(metrics):
            r = i // 3
            c = i % 3
            x = padding + c * col_w
            y = 20 + r * row_h
            
            pilmoji.text((x, y), val, font=font_metric_val, fill=text_color)
            pilmoji.text((x, y + 80), lbl, font=font_metric_lbl, fill="#888888")
        
    blocks.append(blk_grid)
    
    # BLOCK 3: CHART
    if chart_img:
        try:
            # Resize to fit width (leaving padding)
            target_w = img_width - 2 * padding
            ratio = target_w / chart_img.width
            target_h = int(chart_img.height * ratio)
            chart_img = chart_img.resize((target_w, target_h), Image.Resampling.LANCZOS)
            
            # create container
            blk_chart = Image.new("RGB", (img_width, target_h + 40), bg_color)
            blk_chart.paste(chart_img, (padding, 20))
            blocks.append(blk_chart)
        except Exception as e:
            print(f"Error processing chart image: {e}")
            
    # BLOCK 4: SEGMENTS TABLE
    blk_table = Image.new("RGB", (img_width, table_height + 100), bg_color)
    d = ImageDraw.Draw(blk_table)
    
    with Pilmoji(blk_table) as pilmoji:
        pilmoji.text((padding, 20), "📊 Segments", font=font_header, fill=text_color)
        
    # d.text((padding, 20), "📊 Segments", font=font_header, fill=text_color) # Replaced
    
    # Headers
    # Headers
    headers = ["#", "Time", "Dist", "Pace", "SPM", "HR", "DPS", "Type"]
    # Adjust for 1080 width (padding 40 each side = 1000px usable)
    #               #   Time  Dist  Pace  SPM  HR   DPS  Type
    col_widths = [90, 180, 160, 180, 110, 110, 140, 150]
    curr_x = padding
    header_y = 80
    
    for i, h in enumerate(headers):
        d.text((curr_x, header_y), h, font=font_small, fill="#888888")
        curr_x += col_widths[i]
        
    # Rows
    y = header_y + 50
    for i, lap in enumerate(laps):
        # Data prep - similar to report
        num = str(lap.get("lap_number", i+1))
        
        dur_s = lap.get("total_timer_time", 0)
        m = int(dur_s // 60)
        s = int(dur_s % 60)
        dur_str = f"{m}:{s:02}"
        if dur_s >= 3600:
             h = int(dur_s // 3600)
             m = int((dur_s % 3600) // 60)
             dur_str = f"{h}:{m:02}:{s:02}"
        dist_str = f"{int(round(lap.get('total_distance', 0)))}m"
        pace = str(lap.get("avg_500m_split", "-"))
        spm_val = int(lap.get("avg_cadence", 0))
        spm = str(spm_val) if spm_val > 0 else "-"
        
        avg_spd = lap.get("avg_speed", 0)
        cad = lap.get("avg_cadence", 0)
        dps = avg_spd / (cad/60) if cad > 0 else 0
        dps_str = f"{dps:.1f}" if dps > 0 else "-"
        
        # Type / Zone
        l_type_raw = lap.get("type", "Work")
        if l_type_raw == "Rest":
            l_type = "Rest"
        else:
            # Consistent with Markdown report: Use HR/SPM classification
            # We need HR and SPM from lap
            hr_val = lap.get("avg_heart_rate", 0) or 0
            cad_val = int(lap.get("avg_cadence", 0))
            # Need max_hr/resting_hr... they are not passed to generate_share_image currently!
            # We need to default or pass them. 
            # Let's assume defaults for now if not passed, or default to MAX_HR/RESTING_HR constant globals
            l_type = classify_training_zone(hr_val, cad_val, MAX_HR, RESTING_HR)
            if not l_type: l_type = "Work"
            
        hr_val = int(lap.get("avg_heart_rate", 0) or 0)
        hr_str = str(hr_val) if hr_val > 0 else "-"

        row_vals = [num, dur_str, dist_str, pace, spm, hr_str, dps_str, l_type]
        
        curr_x = padding
        # Alternating row color
        if i % 2 == 1:
            d.rectangle([(padding, y-10), (img_width-padding, y+35)], fill="#F8F9FA")
            
        for j, val in enumerate(row_vals):
            d.text((curr_x, y), val, font=font_body, fill=text_color)
            curr_x += col_widths[j]
            
        y += 50
        
    blocks.append(blk_table)
    
    # BLOCK 5: COACH REVIEW
    # Use passed review text (which matches Markdown report)
    if not review_text:
         review_text = "Coach Review Pending..."
         

    # Markdown-Lite Renderer
    lines_to_draw = [] # (text, font, color, x_offset, y_padding_top)
    
    # Pre-process markdown lines
    raw_lines = review_text.split('\n')
    
    # 1. Measurement & Parsing
    simulated_y = 0
    
    def get_text_width(text, font):
        if hasattr(font, 'getlength'):
            return font.getlength(text)
        else:
            return font.getsize(text)[0]

    def wrap_text(txt, font, max_width):
        # Pixel-based wrapping for accurate multi-lingual support
        if not txt: return []
        
        words = []
        # For Chinese, we might want to treat every character as a word roughly, 
        # or just split by standard spaces if mixed.
        # A simple strategy: split by space, but if a segment is huge (likely Chinese without spaces), 
        # split it character by character.
        
        # Simple comprehensive split that preserves existing spaces but allows splitting CJK
        # This regex matches: spaces, OR non-ascii characters (CJK), OR normal words
        # patterns: \s+, [^\x00-\x7F], \S+
        # But keeping it simple: just iterate chars if it's mostly non-ascii?
        # Let's stick to a robust char-by-char accumulation if we are mixed.
        
        lines = []
        current_line = ""
        current_w = 0
        
        # Naive char-by-char wrapping is safest for mixed CJK/English without complex logic
        # Optimization: group words by space?
        # Let's use a dual approach: Split by space first.
        
        raw_words = txt.split(' ')
        for i, w in enumerate(raw_words):
             # Restore the space if it wasn't the last word
             suffix = " " if i < len(raw_words) - 1 else ""
             word_with_space = w + suffix
             
             w_width = get_text_width(word_with_space, font)
             
             # Check for CJK characters in the word (rough check)
             # If it contains CJK, we allow it to split char-by-char to fill the line
             has_cjk = any("\u4e00" <= c <= "\u9fff" for c in w)

             if current_w + w_width <= max_width:
                 current_line += word_with_space
                 current_w += w_width
             else:
                 # If it doesn't fit, we have two choices:
                 # 1. New Line (Standard for English words)
                 # 2. Split (Needed for CJK or Super Long English)
                 
                 should_split = False
                 if get_text_width(w, font) > max_width:
                     should_split = True # Too big for ANY line
                 elif has_cjk:
                     should_split = True # CJK can be split to fill gap
                     
                 if should_split:
                     # Granular fill
                     for char in word_with_space:
                         cw = get_text_width(char, font)
                         if current_w + cw <= max_width:
                             current_line += char
                             current_w += cw
                         else:
                             lines.append(current_line)
                             current_line = char
                             current_w = cw
                 else:
                     # Normal wrap (Start new line with this word)
                     lines.append(current_line)
                     current_line = word_with_space
                     current_w = w_width
                     
        if current_line:
            lines.append(current_line)
            
        return lines

    for line in raw_lines:
        line = line.strip()
        if not line:
            # Paragraph Break - larger gap between sections
            lines_to_draw.append(("", None, None, 0, 30)) # 30px spacer
            continue
        
        # Skip the main "## Coach Review" header since we draw our own title
        if line.startswith("## "):
            continue
            
        if line.startswith("### "):
            # Header - use accent color with emoji preserved
            txt = line.replace("### ", "").replace("**", "")
            wrapped = wrap_text(txt, font_header, img_width - 2*padding)  # Full width
            for i, wl in enumerate(wrapped):
                pad = 25 if i == 0 else 5  # Space before header, tight for wrapped
                lines_to_draw.append((wl, font_header, accent_color, 0, pad))
        
        elif line.startswith("* ") or line.startswith("- "):
            # Bullet - consistent indentation with clean formatting
            txt = line[2:].replace("**", "")  # Remove bullet markers and bold
            
            # Calculate bullet width for hanging indent
            bullet = "• "
            bullet_w = get_text_width(bullet, font_body)
            
            # First line has bullet
            wrapped = wrap_text(bullet + txt, font_body, img_width - 2*padding - 20)
            
            for i, wl in enumerate(wrapped):
                if i == 0:
                    lines_to_draw.append((wl, font_body, "#333333", 10, 8))
                else:
                    # Indent subsequent lines by (10 + bullet_width)
                    # We need to remove the "• " from calculation? No, wrapped lines[1+] don't have it.
                    # But wrap_text includes "• " in the first line's calculation.
                    # The cut point logic handles text flow.
                    # We just need to offset the drawing x
                    x_indent = 10 + int(bullet_w)
                    lines_to_draw.append((wl.lstrip(), font_body, "#333333", x_indent, 3))
                
        elif line.startswith("> "):
            # Quote - styled with left border effect (indent + italic color)
            txt = line.replace("> ", "").replace("**", "")  # Remove quote marker
            wrapped = wrap_text(txt, font_body, img_width - 2*padding - 40)  # Indent for quote border
            for i, wl in enumerate(wrapped):
                pad = 20 if i == 0 else 8
                lines_to_draw.append((wl, font_body, "#1f77b4", 30, pad))  # Blue quote
        else:
            # Body text
            txt = line.replace("**", "")
            wrapped = wrap_text(txt, font_body, img_width - 2*padding)
            for i, wl in enumerate(wrapped):
                pad = 10 if i == 0 else 6
                lines_to_draw.append((wl, font_body, "#444444", 0, pad))
                
    # 2. Canvas Calculation
    # Measure total height - comfortable line heights
    total_review_h = 100 # Title + buffer
    for txt, fnt, col, x, pad in lines_to_draw:
        h = 28  # Tighter body line height
        if fnt == font_header: h = 38  # Header line height
        if not txt: h = 0 # spacer only padding
        total_review_h += h + pad
        
    # Add minimal buffer at bottom
    blk_review = Image.new("RGB", (img_width, total_review_h + 50), bg_color)
    d_rev_lines = ImageDraw.Draw(blk_review)
    # d_rev = ImageDraw.Draw(blk_review) # Replaced
    
    with Pilmoji(blk_review) as pilmoji:
        # Draw Title
        pilmoji.text((padding, 40), "👨‍🏫 Coach Review", font=font_header, fill=text_color)
        d_rev_lines.line([(padding, 90), (padding + 300, 90)], fill="#EEEEEE", width=4)
        
        curr_y = 100
        for txt, fnt, col, x, pad in lines_to_draw:
            curr_y += pad
            if txt:
                pilmoji.text((padding + x, curr_y), txt, font=fnt, fill=col)
                line_h = 28  # Match the calculation above
                if fnt == font_header: line_h = 38
                curr_y += line_h
    
    blocks.append(blk_review)
    
    total_h = sum(b.height for b in blocks)
    final_img = Image.new("RGB", (img_width, total_h + 60), bg_color)  # Just enough for footer
    
    curr_y = 0
    for b in blocks:
        final_img.paste(b, (0, curr_y))
        curr_y += b.height
        
    # Footer
    d_foot = ImageDraw.Draw(final_img)
    # Use Pilmoji for footer too regarding the Robot emoji
    with Pilmoji(final_img) as pilmoji:
        pilmoji.text((padding, total_h + 20), "Generated by Rowing Coach AI 🤖", font=font_small, fill="#CCCCCC")
    
    # Save
    share_path = os.path.join(output_dir, f"{file_prefix}_SHARE.png")
    final_img.save(share_path)
    return share_path

def generate_training_report(data, input_file_path, max_hr_val, resting_hr_val):
    """Generates a Markdown training report."""
    session = data.get("session", {})
    laps = data.get("laps", [])

    # Calculate Totals from Laps (more accurate for segmented data)
    calc_total_dist = sum([l.get("total_distance", 0) for l in laps])
    calc_total_time = sum([l.get("total_timer_time", 0) for l in laps])
    total_dist_km = calc_total_dist / 1000
    
    # 1. Determine Prefix (ROW/ERG)
    is_indoor = False
    if session.get("sub_sport") == "indoor_rowing":
        is_indoor = True
    
    has_gps = False
    if "start_position_lat" in session:
        has_gps = True
    elif laps and laps[0].get("start_position_lat"):
        # Sometimes session doesn't have it but lap does
        has_gps = True
    else:
        # Check records
        for r in data.get("records", [])[:100]: # Check first 100
            if r.get("position_lat"):
                has_gps = True
                break
    
    prefix = "ERG"
    if has_gps:
       prefix = "ROW"
    elif not is_indoor and "SpdCoach" in input_file_path:
       # SpdCoach files without GPS (indoor mode?) or just SpdCoach
       prefix = "ROW" 

    # 2. Determine Timestamp
    start_t = session.get("start_time")
    file_time_str = "UNKNOWN_DATE"
    if start_t:
        try:
            if isinstance(start_t, datetime.datetime):
                dt_utc = start_t
            else:
                dt_utc = datetime.datetime.fromisoformat(str(start_t))
            
            # Time already normalized to local in main()
            file_time_str = dt_utc.strftime("%Y%m%d_%H%M")
        except Exception as e:
            pass
    
    base_filename = f"{prefix}_{file_time_str}"
    output_filename = f"{base_filename}.md"
    
    # Save to the SAME directory as the input file
    output_dir = os.path.dirname(os.path.abspath(input_file_path))
    
    # Generate Chart (In-Memory)
    chart_buffer = None

    if MATPLOTLIB_AVAILABLE:
        # Pass the exact base filename as prefix
        chart_buffer = generate_pacing_chart(data, output_dir, base_filename)
        
    output_path = os.path.join(output_dir, output_filename)

    # --- PRESERVE EXISTING COACH REVIEW ---
    existing_review = None
    if os.path.exists(output_path):
         try:
             with open(output_path, 'r', encoding='utf-8') as old_f:
                 content = old_f.read()
                 # Relaxed match
                 header_str = "## 👨‍🏫 Coach Review"
                 s_idx = content.find(header_str)
                 
                 if s_idx != -1:
                     # Start after header + whitespace
                     sub_start = s_idx + len(header_str)
                     sub = content[sub_start:].lstrip()

                     # Look for next section header or horizontal rule
                     match = re.search(r'\n(## |---)' , sub)
                     if match:
                         existing_review = sub[:match.start()].strip()
                     else:
                         # No next header or rule, take until end of file
                         existing_review = sub.strip()
                     
         except Exception:
             pass
    # --------------------------------------

    
    # TITLE GENERATION
    if is_indoor:
        type_name = "Indoor Rowing"
    else:
        type_name = "On-Water Rowing"

    title_main = f"{type_name} | {total_dist_km:.1f}km Full Analysis"
    image_title = f"{type_name}"

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(f"# {title_main}\n\n")
        
        # Add Training Time Info
        if session.get("start_time"):
            try:
                dt = datetime.datetime.fromisoformat(str(session.get("start_time")))
                # FIT uses UTC. Convert to UTC+8 (Beijing Time)
                dt_local = dt
                time_str = dt_local.strftime("%Y-%m-%d %H:%M")
                f.write(f"* **Date**: {time_str}\n")
            except:
                pass

        # Add Location Info
        # Find first valid coordinates
        start_lat = None
        start_lon = None
        
        # Check session first
        if "start_position_lat" in session and "start_position_long" in session:
             start_lat = session["start_position_lat"]
             start_lon = session["start_position_long"]

        # Fallback to records
        if not start_lat:
             records = data.get("records", [])
             for r in records:
                 if r.get("position_lat") and r.get("position_long"):
                     start_lat = r["position_lat"]
                     start_lon = r["position_long"]
                     break
                     
        if start_lat and start_lon:
            # location_name is already calculated in analyze_rowing now, but get_location_name is cached/cheap?
            # Let's rely on data['location_name'] if available, else calc
            loc_name = data.get("location_name")
            if not loc_name:
                 loc_name = get_location_name(start_lat, start_lon)
            
            if loc_name:
                f.write(f"* **Location**: {loc_name}\n\n")

        # Basic Data Summary (Moved here)
        f.write("## Summary\n\n")
        
        # Calculate Averages (Weighted by time for accuracy)
        avg_cad_val = 0
        cad_prod_sum = 0
        hr_prod_sum = 0
        
        calc_elapsed_time = 0
        calc_move_time = 0
        calc_work_dist = 0
        avg_cad_val = 0
        avg_hr_val = 0
        avg_speed_val = 0
        
        if laps:
            for l in laps:
                t = l.get("total_timer_time", 0)
                e = l.get("total_elapsed_time", 0)
                
                calc_elapsed_time += e
                if l.get("type", "Work") != "Rest":
                    calc_move_time += t
                    calc_work_dist += l.get("total_distance", 0)
                    cad_prod_sum += l.get("avg_cadence", 0) * t
                    hr_prod_sum += l.get("avg_heart_rate", 0) * t
            
            if calc_move_time > 0:
                avg_cad_val = int(cad_prod_sum / calc_move_time)
                avg_hr_val = int(hr_prod_sum / calc_move_time)
                avg_speed_val = calc_work_dist / calc_move_time
            else:
                 avg_speed_val = 0
                 
        avg_pace_str = calculate_split(avg_speed_val)

        f.write(f"*   **Work Distance**: {calc_work_dist/1000:.2f} km\n")
        f.write(f"*   **Total Time (Elapsed)**: {calc_elapsed_time/60:.1f} min\n")
        f.write(f"*   **Moving Time**: {calc_move_time/60:.1f} min\n")
        f.write(f"*   **Avg Pace**: {avg_pace_str} /500m\n")
        f.write(f"*   **Avg Rate**: {avg_cad_val} spm\n")
        f.write(f"*   **Avg HR**: {avg_hr_val} bpm\n")
        
        f.write("\n---\n")
        
        # Insert Chart Image
        f.write("## Pacing Chart\n\n")
        f.write(f"![Chart]({base_filename}.png)\n")
        f.write("\n---\n")
        
        f.write("## Full Segments\n\n")
        f.write("| # | Time | Distance | Pace/500m | SPM | HR | ↓↑ | DPS | Type |\n")
        f.write("| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |\n")

        for i, lap in enumerate(laps):
            num = lap.get("lap_number", i+1)

            # Duration format mm:ss
            dur_s = lap.get("total_timer_time", 0)
            m = int(dur_s // 60)
            s = int(dur_s % 60)
            dur_str = f"{m}:{s:02}"

            if dur_s >= 3600:
                h = int(dur_s // 3600)
                m = int((dur_s % 3600) // 60)
                dur_str = f"{h}:{m:02}:{s:02}"

            dist = lap.get("total_distance", 0)
            dist_str = f"{int(round(dist))}m"

            pace = lap.get("avg_500m_split", "-")
            cad = lap.get("avg_cadence", 0) or 0
            cad_str = str(cad) if cad > 0 else "-"
            hr = lap.get("avg_heart_rate", 0) or 0
            avg_spd = lap.get("avg_speed", 0)

            dps = calculate_dps(avg_spd, cad) if cad > 0 else 0
            dps_str = f"{dps:.1f}m" if dps > 0 else "-"
            hr_str = str(int(hr)) if hr > 0 else "-"

            is_rest = lap.get("type") == "Rest"
            if is_rest:
                note = "Rest"
                hr_min = lap.get("min_heart_rate") or hr
                hr_ext = f"↓{int(hr_min)}" if hr_min > 0 else "-"
                cad_str = "-"
                dps_str = "-"
            else:
                note = classify_training_zone(hr, cad, max_hr_val, resting_hr_val)
                if lap.get("direction"):
                    note = lap["direction"] + " " + note
                hr_max = lap.get("max_heart_rate") or hr
                hr_ext = f"↑{int(hr_max)}" if hr_max > 0 else "-"

            row_str = f"| {num} | {dur_str} | {int(round(dist))}m | {pace} | {cad_str} | {hr_str} | {hr_ext} | {dps_str} | {note} |"
            f.write(row_str + "\n")
            
        f.write("\n---\n")
        
        # Add generated Chart if available


        if not is_indoor:
            f.write("## Best Efforts\n\n")
            
            best_500 = data.get("analysis", {}).get("best_500m")
            best_1k = data.get("analysis", {}).get("best_1k")
            best_2k = data.get("analysis", {}).get("best_2k")
            best_4k = data.get("analysis", {}).get("best_4k")
            best_10k = data.get("analysis", {}).get("best_10k")
            
            if best_500: f.write(f"*   **Fastest 500m**: `{best_500['pace']}` ({best_500['time']})\n")
            if best_1k: f.write(f"*   **Fastest 1000m**: `{best_1k['pace']}` ({best_1k['time']})\n")
            if best_2k: f.write(f"*   **Fastest 2000m**: `{best_2k['pace']}` ({best_2k['time']})\n")
            if best_4k: f.write(f"*   **Fastest 4000m**: `{best_4k['pace']}` ({best_4k['time']})\n")
            if best_10k: f.write(f"*   **Fastest 10000m**: `{best_10k['pace']}` ({best_10k['time']})\n")
                
            if not any([best_500, best_1k, best_2k, best_4k, best_10k]):
                f.write("Insufficient data for best efforts.\n")
                
            f.write("\n---\n")
        f.write("## Coach Review\n\n")
        
        # Preserve existing review or generate placeholder
        if existing_review:
             f.write(existing_review + "\n\n")
             print(f"Preserved existing Coach Review for {output_filename}", file=sys.stderr)
             final_review = existing_review
        else:
             coach_comment = generate_coach_review(data)
             f.write(coach_comment + "\n\n")
             final_review = coach_comment
        
        f.write("\n---\n")

        
    return output_path, chart_buffer, final_review, image_title

def main():
    parser = argparse.ArgumentParser(description="Parse FIT file for Rowing Coach analysis.")
    
    parser.add_argument("file_path", nargs='?', help="Path to the FIT file")
    parser.add_argument("--max-hr", type=int, default=MAX_HR, help="Maximum Heart Rate")
    parser.add_argument("--resting-hr", type=int, default=RESTING_HR, help="Resting Heart Rate")
    parser.add_argument("--build-report", metavar="JSON_FILE", help="Build MD + images from JSON analysis")
    parser.add_argument("--review", type=str, default="", help="Coach review text (for --build-report)")
    parser.add_argument("--xhs-post", type=str, default="", help="XHS social media post text (for --build-report)")
    parser.add_argument("--official-time", type=str, default=None,
                        help="Official/chip result as mm:ss(.ss); written into the race summary")
    parser.add_argument("--rest-label", type=str, default=None,
                        help="Label for Rest segments in tables (e.g. 掉头 when the pause is a turn)")
    parser.add_argument("--segment-label", type=str, default=None,
                        help="Per-segment labels, e.g. \"1=Leg Only,3=Leg Only,11=Body Over\"; "
                             "use when a block is a drill rather than normal rowing")
    parser.add_argument("--reported-hr", type=str, default=None,
                        help="Athlete-reported HR when no strap was worn, as avg/max (e.g. 142/160)")
    parser.add_argument("--course-distance", type=float, default=None,
                        help="Official course length in metres, used to derive the official pace")
    parser.add_argument("--title", type=str, default=None,
                        help="Override the report heading (e.g. a race name); also switches "
                             "the summary to second-precision times")
    parser.add_argument("--trim-seconds", type=float, default=None,
                        help="Drop everything after N seconds from the first record "
                             "(e.g. when the device kept recording past the finish)")
    parser.add_argument("--trim-start-seconds", type=float, default=None,
                        help="Drop everything before N seconds from the first record "
                             "(e.g. when recording began while waiting at the start)")

    
    args = parser.parse_args()

    # Mode: Build report from JSON
    # Mode: Build report from JSON
    if args.build_report:
        json_path = args.build_report
        if not os.path.exists(json_path):
            print(f"Error: JSON file not found: {json_path}")
            sys.exit(1)

        with open(json_path) as f:
            json_data = json.load(f)

        processed_records = json_data.get('processed_records', [])
        for rec in processed_records:
            if 'dt' in rec and isinstance(rec['dt'], str):
                try:
                    rec['dt'] = datetime.datetime.fromisoformat(rec['dt'])
                except:
                    pass

        analyzed_data = {
            'session': json_data.get('session', {}),
            'laps': json_data.get('laps', []),
            'processed_records': processed_records,
            'location_name': json_data.get('location_name'),
            'analysis': {
                'best_500m': json_data.get('best_efforts', {}).get('best_500m', {}),
                'best_1k': json_data.get('best_efforts', {}).get('best_1k', {}),
                'best_2k': json_data.get('best_efforts', {}).get('best_2k', {}),
                'best_4k': json_data.get('best_efforts', {}).get('best_4k', {}),
                'best_10k': json_data.get('best_efforts', {}).get('best_10k', {}),
            },
            'heart_rate_analysis': json_data.get('heart_rate_analysis', {}),
        }

        if args.rest_label:
            analyzed_data.setdefault("session", {})["rest_label"] = args.rest_label
        if args.segment_label:
            labels = {}
            for part in args.segment_label.split(","):
                if "=" in part:
                    k, v = part.split("=", 1)
                    k = k.strip()
                    if k.isdigit():
                        labels[k] = v.strip()
            if labels:
                analyzed_data.setdefault("session", {})["segment_labels"] = labels
        if args.official_time:
            _align_to_official(analyzed_data, args.official_time)
        json_dir = os.path.dirname(json_path) or "."
        json_base = os.path.basename(json_path)
        f_prefix = os.path.splitext(json_base)[0]

        md_path = generate_build_report(analyzed_data, json_dir, f_prefix, args.review,
                                        args.xhs_post, args.title,
                                        args.official_time, args.course_distance,
                                        args.reported_hr)
        print(f"📝 Markdown: {md_path}")

        chart_buffer = generate_pacing_chart(analyzed_data, json_dir, f_prefix)
        if chart_buffer:
            chart_path = _save_chart(analyzed_data, chart_buffer, json_dir, f_prefix)
            if chart_path:
                print(f"🖼️ Chart Image: {chart_path}")
                chart_buffer.seek(0)

        xhs1 = generate_xhs_page1(analyzed_data, json_dir, f_prefix, heading=args.title)
        if xhs1:
            print(f"📱 XHS Page 1: {xhs1}")

        xhs2 = generate_xhs_page2(analyzed_data, json_dir, f_prefix, args.review, heading=args.title)
        if xhs2:
            print(f"📱 XHS Page 2: {xhs2}")

        sys.exit(0)

    # Normal mode: Parse FIT file → JSON only
    if not args.file_path:
        parser.error("file_path is required")

    parsed_data = parse_fit(args.file_path)
    if parsed_data and (args.trim_seconds or args.trim_start_seconds):
        parsed_data = _trim_session(parsed_data, args.trim_seconds, args.trim_start_seconds)
        lo = args.trim_start_seconds or 0
        hi = f"{args.trim_seconds:.0f}s" if args.trim_seconds else "end"
        kept_km = sum(float(l.get('total_distance', 0) or 0) for l in parsed_data.get('laps') or []) / 1000
        print(f"✂️ Trimmed to {lo:.0f}s..{hi} ({kept_km:.2f}km retained)")

    if parsed_data:
        analyzed_data = analyze_rowing(parsed_data, args.max_hr, args.resting_hr)
        # Normalize the session start time to local (UTC+8).
        # NK exports name files with the *local* start time ("... 0207PM.fit"),
        # so prefer that. FIT record times are UTC but carry no offset, and the
        # old "hour 0-4 means UTC" heuristic silently missed every afternoon
        # session (e.g. a 14:07 row was reported as 06:07).
        session = analyzed_data.get("session", {})
        st = session.get("start_time")
        if st:
            if isinstance(st, str): st = datetime.datetime.fromisoformat(st)
            from_name = _start_time_from_filename(args.file_path)
            if from_name and abs((from_name - st).total_seconds()) >= 3600:
                # The filename only carries minutes, so apply the whole-hour
                # offset it implies instead of replacing the value: replacing
                # would throw away the seconds of the FIT timestamp.
                hours = round((from_name - st).total_seconds() / 3600)
                session["start_time"] = (st + datetime.timedelta(hours=hours)).isoformat()
            elif st.hour < 5 or st.hour >= 20:
                session["start_time"] = (st + datetime.timedelta(hours=8)).isoformat()
        # Weather must be looked up AFTER normalisation: it selects the archive
        # hour from start_time, and doing it first picked the UTC hour (01:00 for
        # a 09:46 race), reporting the wrong sky and wind.
        _enrich_session_weather(analyzed_data)
        _estimate_current(analyzed_data)
        json_path = export_analysis_json(analyzed_data, args.file_path, args.max_hr, args.resting_hr)
        print(f"✅ Analysis JSON generated: {json_path}")
    else:
        sys.exit(1)

def _save_chart(data, chart_buffer, output_dir, file_prefix):
    """Save combined chart image. Returns chart_path or None."""
    chart_filename = f"{file_prefix}.png"
    chart_path = os.path.join(output_dir, chart_filename)
    try:
        combo_buffer = generate_combined_chart_image(data, chart_buffer)
        save_buf = combo_buffer if combo_buffer else chart_buffer
        with open(chart_path, "wb") as f:
            f.write(save_buf.getbuffer())
        print(f"✅ Chart image saved: {chart_path}")
        chart_buffer.seek(0)
        return chart_path
    except Exception as e:
        print(f"⚠️ Could not save separate chart image: {e}")
        return None


def _load_font(candidates, size):
    """Try font candidates in order, return first that works."""
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            continue
    return ImageFont.load_default()

def _draw_gradient(draw, width, height, top_color, mid_color, bot_color):
    """Draw vertical three-stop gradient."""
    for y in range(height):
        if y < height * 0.3:
            t = y / (height * 0.3)
            r = int(top_color[0] + (mid_color[0] - top_color[0]) * t)
            g = int(top_color[1] + (mid_color[1] - top_color[1]) * t)
            b = int(top_color[2] + (mid_color[2] - top_color[2]) * t)
        else:
            t = (y - height * 0.3) / (height * 0.7)
            r = int(mid_color[0] + (bot_color[0] - mid_color[0]) * t)
            g = int(mid_color[1] + (bot_color[1] - mid_color[1]) * t)
            b = int(mid_color[2] + (bot_color[2] - mid_color[2]) * t)
        draw.line([(0, y), (width, y)], fill=(r, g, b))

def _estimate_current(data):
    """Estimate water current speed from opposite-direction segment pairs."""
    import math
    records = data.get("processed_records", [])
    laps = data.get("laps", [])
    if not records or not laps:
        return
    # Calculate heading and avg speed per work segment
    seg_info = []
    cum_dist = 0
    for lap in laps:
        d = float(lap.get("total_distance", 0))
        seg_start = cum_dist; seg_end = cum_dist + d; cum_dist = seg_end
        if lap.get("type") == "Rest" or d < 500:
            continue
        lats, lons, speeds = [], [], []
        for r in records:
            rd = r.get("distance", 0) or 0
            if seg_start <= rd <= seg_end:
                lat = r.get("position_lat"); lon = r.get("position_long")
                spd = r.get("speed", 0) or 0
                if lat and lon:
                    lats.append(lat * 180.0 / (2**31))
                    lons.append(lon * 180.0 / (2**31))
                    speeds.append(spd)
        if len(lats) < 3:
            continue
        dlat = lats[-1] - lats[0]; dlon = lons[-1] - lons[0]
        x = math.cos(math.radians(sum(lats)/len(lats))) * dlon
        heading = math.degrees(math.atan2(x, dlat)) % 360
        avg_spd = float(lap.get("avg_speed", 0))  # segment avg speed, not raw GPS
        avg_hr = float(lap.get("avg_heart_rate", 0))
        seg_info.append({"num": lap.get("lap_number", 0), "dist": d, "heading": heading,
                         "speed": avg_spd, "hr": avg_hr, "type": lap.get("type", "")})
    # Find best opposite-direction pair (closest distance match)
    best_pair = None
    best_dist_ratio = 0
    for i in range(len(seg_info)):
        for j in range(i+1, len(seg_info)):
            a, b = seg_info[i], seg_info[j]
            heading_diff = abs(a["heading"] - b["heading"])
            if heading_diff > 180: heading_diff = 360 - heading_diff
            if heading_diff < 150 or heading_diff > 210:
                continue
            # Prefer adjacent or near-adjacent segments (same out-and-back stretch)
            seg_gap = abs(seg_info.index(a) - seg_info.index(b))
            if seg_gap > 2: continue
            dist_ratio = min(a["dist"], b["dist"]) / max(a["dist"], b["dist"])
            if seg_gap < 2 and dist_ratio >= 0.7:
                dist_ratio += 0.5  # bonus for adjacent segments
            if dist_ratio > best_dist_ratio:
                best_dist_ratio = dist_ratio
                best_pair = (a, b)

    if best_pair:
        a, b = best_pair
        # HR-normalize: scale the higher-HR segment's speed down
        spd_a = a["speed"]; spd_b = b["speed"]
        if a["hr"] > b["hr"] and b["hr"] > 0:
            spd_a *= b["hr"] / a["hr"]
        elif b["hr"] > a["hr"] and a["hr"] > 0:
            spd_b *= a["hr"] / b["hr"]
        current = abs(spd_a - spd_b) / 2
        # Annotate the two segments
        for lap in laps:
            if lap.get("lap_number") == a["num"]:
                lap["direction"] = "→" if a["heading"] < 180 else "←"
                lap["current_mps"] = round(current, 2)
            if lap.get("lap_number") == b["num"]:
                lap["direction"] = "→" if b["heading"] < 180 else "←"
                lap["current_mps"] = round(current, 2)
        data["estimated_current_mps"] = round(current, 2)
        # Current direction = direction of the faster segment (with-current = faster)
        faster_seg = a if spd_a > spd_b else b
        data["current_direction"] = "eastward" if faster_seg["heading"] < 180 else "westward"

def _enrich_session_weather(data):
    """Fetch city and weather for the session and store in session dict."""
    session = data.get("session", {})
    if session.get("sub_sport") == "indoor_rowing":
        return
    lat_raw = session.get("start_position_lat")
    lon_raw = session.get("start_position_long")
    start_t = session.get("start_time")
    if not lat_raw or not lon_raw or not start_t:
        return
    try:
        lat = lat_raw * 180.0 / (2**31)
        lon = lon_raw * 180.0 / (2**31)
        dt = datetime.datetime.fromisoformat(str(start_t))
        dt_local = dt
        city = _fetch_city(lat, lon)
        if city:
            session["city"] = city
        weather, wind = _fetch_weather(lat, lon, dt_local)
        if weather:
            session["weather"] = weather.strip(" ·")
        if wind:
            session["wind"] = wind
    except Exception:
        pass

def _fetch_city(lat, lon):
    """Reverse geocode lat/lon to city name via OpenStreetMap Nominatim HTTP API."""
    try:
        import urllib.request, json
        url = (
            f"https://nominatim.openstreetmap.org/reverse?"
            f"lat={lat:.5f}&lon={lon:.5f}&format=json&accept-language=zh"
        )
        req = urllib.request.Request(url, headers={"User-Agent": "rowing-coach"})
        resp = urllib.request.urlopen(req, timeout=10)
        data = json.loads(resp.read())
        addr = data.get("address", {})
        city = addr.get("state") or addr.get("city") or addr.get("town") or addr.get("county") or ""
        return city if city else ""
    except Exception:
        pass
    return ""

def _fetch_weather(lat, lon, dt):
    """Fetch historical weather from Open-Meteo. Returns '☀️ 晴 18°C' or '' on failure."""
    try:
        import urllib.request, json
        date_str = dt.strftime("%Y-%m-%d")
        url = (
            f"http://archive-api.open-meteo.com/v1/archive?"
            f"latitude={lat:.4f}&longitude={lon:.4f}"
            f"&start_date={date_str}&end_date={date_str}"
            f"&hourly=temperature_2m,weather_code,wind_speed_10m,wind_direction_10m"
            f"&timezone=auto"
        )
        req = urllib.request.urlopen(url, timeout=10)
        data = json.loads(req.read())
        hourly = data.get("hourly", {})
        times = hourly.get("time", [])
        temps = hourly.get("temperature_2m", [])
        codes = hourly.get("weather_code", [])
        if not times or not temps:
            return "", "", ""
        # Find closest hour
        target_hour = dt.hour
        best_idx = 0
        best_diff = 999
        for i, t in enumerate(times):
            h = int(t.split("T")[1].split(":")[0]) if "T" in t else 0
            diff = abs(h - target_hour)
            if diff < best_diff:
                best_diff = diff
                best_idx = i
        temp = int(round(temps[best_idx]))
        code = codes[best_idx] if best_idx < len(codes) else 0
        # WMO weather code to emoji + description
        weather_map = {
            0: ("☀️", "晴"), 1: ("☀️", "少云"), 2: ("⛅", "多云"),
            3: ("☁️", "阴"), 45: ("☁️", "雾"), 48: ("☁️", "雾凇"),
            51: ("☔", "小雨"), 53: ("☔", "中雨"), 55: ("☔", "大雨"),
            61: ("☔", "小雨"), 63: ("☔", "中雨"), 65: ("☔", "大雨"),
            71: ("☃️", "小雪"), 73: ("☃️", "中雪"), 75: ("☃️", "大雪"),
            80: ("☔", "阵雨"), 81: ("☔", "中阵雨"), 82: ("☔", "大阵雨"),
            95: ("☔", "雷暴"), 96: ("☔", "雷暴冰雹"), 99: ("☔", "强雷暴"),
        }
        emoji, desc = weather_map.get(code, ("", ""))
        weather_str = f"{emoji} {desc} {temp}°C" if emoji else f"{temp}°C"

        # Wind matters for rowing: it changes the apparent load per leg.
        wind_str = ""
        try:
            ws = hourly.get("wind_speed_10m") or []
            wd = hourly.get("wind_direction_10m") or []
            if ws and wd and best_idx < len(ws) and ws[best_idx] is not None:
                dirs = ["北", "东北", "东", "东南", "南", "西南", "西", "西北"]
                compass = dirs[int((wd[best_idx] % 360) / 45 + 0.5) % 8]
                wind_str = f"{compass}风 {ws[best_idx]:.0f}km/h"
        except (TypeError, ValueError, IndexError):
            pass
        return weather_str, wind_str
    except Exception:
        return "", ""

def generate_xhs_page1(data, output_dir, file_prefix, heading=None):
    if not PIL_AVAILABLE: return None
    session = data.get("session", {}); laps = data.get("laps", [])
    is_indoor = session.get("sub_sport") == "indoor_rowing"
    # A race passes its event name here so the card leads with the race, not "水上训练".
    type_label = heading or ("\U0001f6a3 \u5ba4\u5185\u5212\u8239" if is_indoor else "\U0001f6a3 \u6c34\u4e0a\u8bad\u7ec3")
    img_width = 900; padding = 24
    bg_top = (10,22,40); bg_mid = (26,42,74); bg_bot = (15,32,64)
    accent = (91,192,190); gold = (200,180,155)
    c_blue = (31,119,180); c_orange = (255,127,14); c_red = (214,39,40)
    t_white = (232,236,241); t_muted = (136,153,170); t_dim = (85,102,119)
    c_bg = (255,255,255,13); c_border = (255,255,255,20)
    font_list = [
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc",
        "/Library/Fonts/Arial Unicode.ttf",
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    ]
    lf = lambda sz: _load_font(font_list, sz)
    ft_hero = lf(48); ft_unit = lf(24); ft_label = lf(18)
    ft_title = lf(28); ft_date = lf(20)
    ft_sec = lf(22); ft_mv = lf(28); ft_ml = lf(16)
    ft_footer = lf(18)
    st = session.get("start_time"); date_str = ""
    if st:
        try:
            if isinstance(st, str): dt = datetime.datetime.fromisoformat(st)
            else: dt = st
            dt = dt
            wd = ["\u4e00","\u4e8c","\u4e09","\u56db","\u4e94","\u516d","\u65e5"][dt.weekday()]
            h = dt.hour
            tod = "\u6e05\u6668" if 5<=h<9 else ("\u4e0a\u5348" if 9<=h<12 else ("\u4e0b\u5348" if 12<=h<18 else "\u665a\u95f4"))
            date_str = f"{dt.year}\u5e74{dt.month}\u6708{dt.day}\u65e5 \u00b7 \u661f\u671f{wd} \u00b7 {tod}"
            city = session.get("city",""); weather = session.get("weather","")
            if city: date_str += f" \u00b7 {city}"
            if weather: date_str += f" · {weather}"
        except: pass
    wlaps = [l for l in laps if l.get("type")!="Rest"]
    # Card totals span every segment, including a mid-race turn: the boat was
    # still racing, so excluding that time understates how long the race took.
    td = sum(float(l.get("total_distance",0) or 0) for l in laps)/1000
    tt = sum(float(l.get("total_timer_time",0) or 0) for l in laps)/60
    # Prefer the calibrated elapsed time, then the official result. Summing lap
    # times drops the gaps between laps (58:33 vs the real 58:45.54).
    elapsed_min = float(session.get("total_elapsed_time") or 0) / 60
    official = session.get("official_time")
    if official:
        tt = _hms_to_sec(official) / 60 or tt
    elif elapsed_min > 0:
        tt = elapsed_min
    aps = 500/((td*1000)/(tt*60)) if td>0 and tt>0 else 0
    ps = f"{int(aps//60)}:{int(aps%60):02d}" if aps>0 else "--:--"
    tspm=tdps=cnt=0
    hr_prod=0; hr_time=0
    for l in laps:
        spm=float(l.get("avg_cadence",0)); hr=float(l.get("avg_heart_rate",0))
        spd=float(l.get("avg_speed",0))
        t=float(l.get("total_timer_time",0))
        if spm>0:
            tspm+=spm; cnt+=1
            if spd>0.5 and spm>0: tdps+=spd/(spm/60)
        if l.get("type","Work")!="Rest" and hr>0 and t>0:
            hr_prod+=hr*t; hr_time+=t
    # Rating and DPS are both time-weighted so they agree with the pace shown
    # beside them: pace = 500 / (rate * DPS).
    asp = work_cadence(laps)
    if asp <= 0 and cnt > 0:
        asp = tspm/cnt
    ahr = int(hr_prod/hr_time) if hr_time>0 else 0
    # DPS = total work distance / total strokes (see work_dps), so the long
    # steady piece dominates rather than each lap counting equally.
    adp = work_dps(laps)
    if adp <= 0 and cnt > 0:
        adp = tdps/cnt
    hero_h = 260
    hero = Image.new("RGBA", (img_width, hero_h))
    hd = ImageDraw.Draw(hero)
    _draw_gradient(hd, img_width, hero_h, bg_top, bg_mid, bg_bot)
    with Pilmoji(hero) as p:
        p.text((img_width//2, 40), type_label, fill=accent, font=ft_title, anchor="ma")
    with Pilmoji(hero) as p:
        p.text((img_width//2, 75), date_str, fill=t_muted, font=ft_date, anchor="ma")
    cols = [int(img_width*0.21), int(img_width*0.5), int(img_width*0.79)]
    hlbl = ["\u8ddd\u79bb", "\u7528\u65f6", "\u5e73\u5747\u914d\u901f"]
    # Show the duration to the second: rounding to whole minutes hides real
    # differences (58:01 vs 58:33 both read "58 min"). An official result is
    # printed verbatim so the card matches the result sheet exactly.
    if official:
        _o = int(_hms_to_sec(official))   # whole seconds, truncated
        _oh, _orem = divmod(_o, 3600)
        _om, _os = divmod(_orem, 60)
        _tstr = f"{_oh}:{_om:02d}:{_os:02d}" if _oh else f"{_om}:{_os:02d}"
    else:
        _tot = int(round(tt * 60))
        _h, _rem = divmod(_tot, 3600)
        _m, _s2 = divmod(_rem, 60)
        _tstr = f"{_h}:{_m:02d}:{_s2:02d}" if _h else f"{_m}:{_s2:02d}"
    htxt = [f"{td:.1f} km", _tstr, f"{ps} /500m"]
    hcol = [gold, gold, accent]
    for i in range(3):
        hd.text((cols[i], 140), htxt[i], fill=hcol[i], font=ft_hero, anchor="ma")
        hd.text((cols[i], 195), hlbl[i], fill=t_muted, font=ft_label, anchor="ma")
    met_h = 100
    mcard = Image.new("RGBA", (img_width-2*padding, met_h))
    md = ImageDraw.Draw(mcard)
    md.rounded_rectangle([(0,0),(img_width-2*padding,met_h)], radius=14, fill=c_bg, outline=c_border, width=1)
    mlbl = ["\u6868\u9891 /min", "\u5fc3\u7387 bpm", "DPS m/\u6868"]
    mval = [f"{asp:.1f}", f"{ahr:.0f}", f"{adp:.1f}"]
    for i in range(3):
        cx = (img_width-2*padding)*(0.17+i*0.33)
        md.text((cx, 22), mval[i], fill=t_white, font=ft_mv, anchor="ma")
        md.text((cx, 60), mlbl[i], fill=t_muted, font=ft_ml, anchor="ma")
    chart_cards = []
    chart_h = 280
    cw = img_width - 2*padding - 40
    ch = chart_h - 48
    types = [("pace", c_blue, "\u914d\u901f"), ("spm", c_orange, "\u6868\u9891"), ("hr", c_red, "\u5fc3\u7387")]
    for ct, clr, lbl in types:
        buf = generate_pacing_chart(data, output_dir, file_prefix, dark_mode=True, chart_type=ct)
        if buf:
            cimg = Image.open(buf)
            card = Image.new("RGBA", (img_width-2*padding, chart_h))
            cd = ImageDraw.Draw(card)
            cd.rounded_rectangle([(0,0),(img_width-2*padding,chart_h)], radius=14, fill=(248,249,250,255), outline=c_border, width=1)
            cd.rectangle([(0,0),(4,chart_h)], fill=clr)
            cd.text((20,12), lbl, fill=clr, font=ft_sec, anchor="lm")
            resized = cimg.resize((cw, ch), Image.LANCZOS)
            card.paste(resized, (20, 36))
            chart_cards.append(card)
    ft_h = 80
    footer = Image.new("RGBA", (img_width, ft_h))
    fd = ImageDraw.Draw(footer)
    _draw_gradient(fd, img_width, ft_h, bg_bot, bg_bot, bg_bot)
    fd.text((img_width//2, 20), "1/2", fill=t_muted, font=ft_footer, anchor="ma")
    fd.text((img_width//2, 48), "#\u8d5b\u8247 #rowing #\u6c34\u4e0a\u8bad\u7ec3 #\u6bcf\u65e5\u6253\u5361", fill=t_dim, font=ft_footer, anchor="ma")
    gap = 8
    total_h = hero_h + met_h + len(chart_cards)*chart_h + ft_h + (len(chart_cards)+3)*gap
    final = Image.new("RGB", (img_width, total_h))
    fd2 = ImageDraw.Draw(final)
    _draw_gradient(fd2, img_width, total_h, bg_top, bg_mid, bg_bot)
    y = 0
    final.paste(hero, (0,y), hero); y += hero_h + gap
    final.paste(mcard, (padding,y), mcard); y += met_h + gap
    for cc in chart_cards:
        final.paste(cc, (padding,y), cc); y += chart_h + gap
    final.paste(footer, (0, total_h-ft_h), footer)
    path = os.path.join(output_dir, f"{file_prefix}_XHS_1.png")
    final.save(path)
    return path


def generate_xhs_page2(data, output_dir, file_prefix, review_text="", heading=None):
    if not PIL_AVAILABLE: return None
    session = data.get("session", {}); laps = data.get("laps", [])
    is_indoor = session.get("sub_sport") == "indoor_rowing"
    type_label = heading or ("\U0001f6a3 \u5ba4\u5185\u5212\u8239" if is_indoor else "\U0001f6a3 \u6c34\u4e0a\u8bad\u7ec3")
    img_width = 900; padding = 24
    bg_top = (10,22,40); bg_mid = (26,42,74); bg_bot = (15,32,64)
    accent = (91,192,190); gold = (200,180,155)
    t_white = (232,236,241); t_muted = (136,153,170); t_dim = (85,102,119)
    c_bg = (255,255,255,13); c_border = (255,255,255,20)
    font_list = ["/System/Library/Fonts/PingFang.ttc", "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc", "/System/Library/Fonts/STHeiti Light.ttc",
        "/Library/Fonts/Arial Unicode.ttf", "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"]
    lf = lambda sz: _load_font(font_list, sz)
    ft_title = lf(26); ft_date = lf(18)
    ft_hero = lf(48); ft_unit = lf(24); ft_label = lf(18)
    ft_sec = lf(22); ft_mv = lf(24); ft_ml = lf(14)
    ft_th = lf(16); ft_tb = lf(20); ft_footer = lf(18)
    ft_rv_title = lf(20); ft_rv_body = lf(17)
    st = session.get("start_time"); date_str = ""
    if st:
        try:
            if isinstance(st, str): dt = datetime.datetime.fromisoformat(st)
            else: dt = st
            dt = dt
            wd = ["\u4e00","\u4e8c","\u4e09","\u56db","\u4e94","\u516d","\u65e5"][dt.weekday()]
            h = dt.hour
            tod = "\u6e05\u6668" if 5<=h<9 else ("\u4e0a\u5348" if 9<=h<12 else ("\u4e0b\u5348" if 12<=h<18 else "\u665a\u95f4"))
            date_str = f"{dt.year}\u5e74{dt.month}\u6708{dt.day}\u65e5 \u00b7 \u661f\u671f{wd} \u00b7 {tod}"
            city = session.get("city",""); weather = session.get("weather","")
            if city: date_str += f" \u00b7 {city}"
            if weather: date_str += f" · {weather}"
        except: pass
    wlaps = [l for l in laps if l.get("type")!="Rest"]
    # Card totals span every segment, including a mid-race turn: the boat was
    # still racing, so excluding that time understates how long the race took.
    td = sum(float(l.get("total_distance",0) or 0) for l in laps)/1000
    tt = sum(float(l.get("total_timer_time",0) or 0) for l in laps)/60
    # Prefer the calibrated elapsed time, then the official result. Summing lap
    # times drops the gaps between laps (58:33 vs the real 58:45.54).
    elapsed_min = float(session.get("total_elapsed_time") or 0) / 60
    official = session.get("official_time")
    if official:
        tt = _hms_to_sec(official) / 60 or tt
    elif elapsed_min > 0:
        tt = elapsed_min
    aps = 500/((td*1000)/(tt*60)) if td>0 and tt>0 else 0
    ps = f"{int(aps//60)}:{int(aps%60):02d}" if aps>0 else "--:--"
    tspm=tdps=cnt=0
    hr_prod=0; hr_time=0
    for l in laps:
        spm=float(l.get("avg_cadence",0)); hr=float(l.get("avg_heart_rate",0))
        spd=float(l.get("avg_speed",0))
        t=float(l.get("total_timer_time",0))
        if spm>0:
            tspm+=spm; cnt+=1
            if spd>0.5 and spm>0: tdps+=spd/(spm/60)
        if l.get("type","Work")!="Rest" and hr>0 and t>0:
            hr_prod+=hr*t; hr_time+=t
    # Rating and DPS are both time-weighted so they agree with the pace shown
    # beside them: pace = 500 / (rate * DPS).
    asp = work_cadence(laps)
    if asp <= 0 and cnt > 0:
        asp = tspm/cnt
    ahr = int(hr_prod/hr_time) if hr_time>0 else 0
    # DPS = total work distance / total strokes (see work_dps), so the long
    # steady piece dominates rather than each lap counting equally.
    adp = work_dps(laps)
    if adp <= 0 and cnt > 0:
        adp = tdps/cnt
    hero_h = 260
    hero = Image.new("RGBA", (img_width, hero_h))
    hd = ImageDraw.Draw(hero)
    _draw_gradient(hd, img_width, hero_h, bg_top, bg_mid, bg_bot)
    with Pilmoji(hero) as p:
        p.text((img_width//2, 40), type_label, fill=accent, font=ft_title, anchor="ma")
    with Pilmoji(hero) as p:
        p.text((img_width//2, 75), date_str, fill=t_muted, font=ft_date, anchor="ma")
    cols = [int(img_width*0.21), int(img_width*0.5), int(img_width*0.79)]
    hlbl = ["\u8ddd\u79bb", "\u7528\u65f6", "\u5e73\u5747\u914d\u901f"]
    # Show the duration to the second: rounding to whole minutes hides real
    # differences (58:01 vs 58:33 both read "58 min"). An official result is
    # printed verbatim so the card matches the result sheet exactly.
    if official:
        _o = int(_hms_to_sec(official))   # whole seconds, truncated
        _oh, _orem = divmod(_o, 3600)
        _om, _os = divmod(_orem, 60)
        _tstr = f"{_oh}:{_om:02d}:{_os:02d}" if _oh else f"{_om}:{_os:02d}"
    else:
        _tot = int(round(tt * 60))
        _h, _rem = divmod(_tot, 3600)
        _m, _s2 = divmod(_rem, 60)
        _tstr = f"{_h}:{_m:02d}:{_s2:02d}" if _h else f"{_m}:{_s2:02d}"
    htxt = [f"{td:.1f} km", _tstr, f"{ps} /500m"]
    hcol = [gold, gold, accent]
    for i in range(3):
        hd.text((cols[i], 140), htxt[i], fill=hcol[i], font=ft_hero, anchor="ma")
        hd.text((cols[i], 195), hlbl[i], fill=t_muted, font=ft_label, anchor="ma")
    met_h = 100
    mcard = Image.new("RGBA", (img_width-2*padding, met_h))
    md = ImageDraw.Draw(mcard)
    md.rounded_rectangle([(0,0),(img_width-2*padding,met_h)], radius=14, fill=c_bg, outline=c_border, width=1)
    mlbl = ["\u6868\u9891 /min", "\u5fc3\u7387 bpm", "DPS m/\u6868"]
    mval = [f"{asp:.1f}", f"{ahr:.0f}", f"{adp:.1f}"]
    for i in range(3):
        cx = (img_width-2*padding)*(0.17+i*0.33)
        md.text((cx, 18), mval[i], fill=t_white, font=ft_mv, anchor="ma")
        md.text((cx, 50), mlbl[i], fill=t_muted, font=ft_ml, anchor="ma")
    show_laps = laps
    title_h = 48; header_h = 30; row_h = 52
    tbl_h = title_h + header_h + len(show_laps)*row_h + 16
    tbl = Image.new("RGBA", (img_width-2*padding, tbl_h))
    td2 = ImageDraw.Draw(tbl)
    td2.rounded_rectangle([(0,0),(img_width-2*padding,tbl_h)], radius=14, fill=c_bg, outline=c_border, width=1)
    with Pilmoji(tbl) as p:
        p.text(((img_width-2*padding)//2, 20), "\U0001f4cb \u5206\u6bb5\u8be6\u60c5", fill=accent, font=ft_sec, anchor="ma")
    cols_def = [
        ("#",0.04),("\u65f6\u95f4",0.11),("\u8ddd\u79bb",0.11),("\u914d\u901f",0.12),
        ("\u6868\u9891",0.09),("\u5fc3\u7387",0.09),("\u2193\u2191",0.12),("DPS",0.12),
        ("\u7c7b\u578b",0.09)
    ]
    col_w = img_width-2*padding-32
    col_x = [16+int(col_w*sum(c[1] for c in cols_def[:j]))+(8 if j>0 else 0) for j in range(len(cols_def))]
    col_cx = [col_x[j]+int(col_w*cols_def[j][1]/2) for j in range(len(cols_def))]
    hy = title_h+8
    for j,(lbl,_) in enumerate(cols_def):
        td2.text((col_cx[j],hy), lbl, fill=t_dim, font=ft_th, anchor="mm")
    fdy = title_h+header_h+4
    for i, lap in enumerate(show_laps):
        rcy = fdy + i*row_h + row_h//2
        ir = lap.get("type")=="Rest"
        if ir: rc = (110,125,140)
        else:
            hrv=float(lap.get("avg_heart_rate",0)); smv=float(lap.get("avg_cadence",0))
            zn = classify_training_zone(hrv, smv)
            rc = (255,195,130) if zn in ("AT","TR","AN") else (210,220,235)
        ts = float(lap.get("total_timer_time",0))
        m=int(ts//60); s=int(ts%60); tstr=f"{m}:{s:02d}"
        if ts>=3600: h=int(ts//3600); m=int((ts%3600)//60); tstr=f"{h}:{m:02d}:{s:02d}"
        dst=float(lap.get("total_distance",0)); dstr=f"{int(round(dst))}m"
        pc=lap.get("avg_500m_split","-"); slbl=str(i+1)
        if ir:
            smt="-"; hr_avg=float(lap.get("avg_heart_rate",0))
            hrt=f"{hr_avg:.0f}" if hr_avg>0 else "-"
            hre=float(lap.get("min_heart_rate")or hr_avg); het=f"\u2193{hre:.0f}" if hre>0 else "-"
            dpt="-"
        else:
            cd=float(lap.get("avg_cadence",0)); smt=f"{cd:.0f}"
            hr_avg=float(lap.get("avg_heart_rate",0)); hrt=f"{hr_avg:.0f}" if hr_avg>0 else "-"
            hre=float(lap.get("max_heart_rate")or hr_avg); het=f"\u2191{hre:.0f}" if hre>0 else "-"
            spd=float(lap.get("avg_speed",0))
            dpt=f"{spd/(cd/60):.1f}" if cd>0 and spd>0.5 else "-"
        if ir: stype = session.get("rest_label") or "\u4f11\u606f"
        else: stype=classify_training_zone(float(lap.get("avg_heart_rate",0)),float(lap.get("avg_cadence",0)))
        rd=[slbl,tstr,dstr,pc,smt,hrt,het,dpt,stype]
        for j,val in enumerate(rd):
            td2.text((col_cx[j],rcy),val,fill=rc,font=ft_tb,anchor="mm")
    review_cards = []
    if review_text:
        sections = []
        markers = [("Highlights","\U0001f31f","\u4eae\u70b9"),
                   ("Improvements","\u26a1","\u6539\u8fdb"),
                   ("Next Session","\U0001f3af","\u4e0b\u6b21\u8bad\u7ec3")]
        tx = review_text
        for mk, emoji, title in markers:
            # Search for English and Chinese header variants
            patterns = [
                f"### {mk}",           # ### Highlights
                f"**{mk}**",           # **Highlights**
                mk,                    # Highlights
                f"### {emoji} {title}", # ### \ud83c\udf1f \u4eae\u70b9
                f"### {emoji}",        # ### \ud83c\udf1f
                f"### {title}",        # ### \u4eae\u70b9
            ]
            pos = -1; plen = 0
            for p in patterns:
                idx = tx.find(p)
                if idx >= 0 and (pos < 0 or idx < pos): pos = idx; plen = len(p)
            if pos >= 0:
                start = pos + plen
                # Skip remaining text on the header line (e.g. "\u7a7a\u95f4"
                # after matching "### \u26a1 \u6539\u8fdb")
                nl = tx.find("\n", start)
                if nl >= 0: start = nl + 1
                end = len(tx)
                # Only terminate at the next ### section header. Do NOT
                # use ** or emoji as terminators \u2014 review content uses
                # **bold** and emoji within bullet points.
                ni = tx.find("### ", start)
                if ni >= 0 and ni < end: end = ni
                content = tx[start:end].strip().strip("-*").strip()
                if content: sections.append((emoji, title, content))
        for emoji, title, content in sections:
            max_w = img_width - 2*padding - 48
            lines_w = []
            for para in content.split("\n"):
                para = para.strip()
                if not para: continue
                words = ""
                for ch in para:
                    trial = words + ch
                    try: w = ft_rv_body.getlength(trial)
                    except: w = ft_rv_body.getsize(trial)[0]
                    if w > max_w and words:
                        lines_w.append(words); words = ch
                    else: words = trial
                if words: lines_w.append(words)
            card_h = 56 + len(lines_w)*26 + 16
            card = Image.new("RGBA", (img_width-2*padding, card_h))
            cd2 = ImageDraw.Draw(card)
            # Card with subtle accent background
            cd2.rounded_rectangle([(0,0),(img_width-2*padding,card_h)], radius=12,
                                  fill=(91,192,190,12), outline=(91,192,190,30), width=1)
            cd2.rectangle([(0,0),(5,card_h)], fill=accent)
            with Pilmoji(card) as p:
                p.text((24,18), f"{emoji} {title}", fill=(200,220,240), font=ft_rv_title)
            for li, ln in enumerate(lines_w):
                cd2.text((24, 52+li*26), ln, fill=(180,195,215), font=ft_rv_body)
            review_cards.append(card)
    ft_h = 80
    footer = Image.new("RGBA", (img_width, ft_h))
    fd = ImageDraw.Draw(footer)
    _draw_gradient(fd, img_width, ft_h, bg_bot, bg_bot, bg_bot)
    fd.text((img_width//2, 20), "2/2", fill=t_muted, font=ft_footer, anchor="ma")
    fd.text((img_width//2, 48), "#\u8d5b\u8247 #rowing #\u6c34\u4e0a\u8bad\u7ec3 #\u6bcf\u65e5\u6253\u5361", fill=t_dim, font=ft_footer, anchor="ma")
    gap = 8
    total_h = hero_h + met_h + tbl_h + sum(c.size[1] for c in review_cards) + ft_h
    total_h += (3 + len(review_cards))*gap
    final = Image.new("RGB", (img_width, total_h))
    fd2 = ImageDraw.Draw(final)
    _draw_gradient(fd2, img_width, total_h, bg_top, bg_mid, bg_bot)
    y = 0
    final.paste(hero, (0,y), hero); y += hero_h + gap
    final.paste(mcard, (padding,y), mcard); y += met_h + gap
    final.paste(tbl, (padding,y), tbl); y += tbl_h + gap
    for rc in review_cards:
        final.paste(rc, (padding,y), rc); y += rc.size[1] + gap
    final.paste(footer, (0, total_h-ft_h), footer)
    path = os.path.join(output_dir, f"{file_prefix}_XHS_2.png")
    final.save(path)
    return path


def generate_combined_chart_image(data, chart_buf):
    """
    Combines the pacing chart (from buffer) with a segments table.
    Styled similar to the share image segments table.
    Returns a bytes buffer of the PNG image.
    """
    # 1. Load Chart
    chart_buf.seek(0)
    try:
        chart_img = Image.open(chart_buf)
    except Exception as e:
        print(f"Error loading chart for combo: {e}")
        return None

    laps = data.get("laps", [])
    if not laps:
        return chart_buf # Return original if no laps

    # 2. Config
    img_width = 1200
    bg_color = "#FFFFFF"
    text_color = "#333333"
    padding = 40
    
    # Fonts (Duplicated for standalone safety)
    font_candidates = [
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc",
        "/Library/Fonts/Arial Unicode.ttf",
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"
    ]
    font_path = None
    for fp in font_candidates:
        if os.path.exists(fp):
            font_path = fp
            break
    if not font_path: font_path = "/System/Library/Fonts/Supplemental/Arial.ttf"
    
    try:
        font_header = ImageFont.truetype(font_path, 36)
        font_body = ImageFont.truetype(font_path, 28)
        font_small = ImageFont.truetype(font_path, 24)
        font_subtitle = ImageFont.truetype(font_path, 20) # Even smaller
    except:
        font_header = ImageFont.load_default()
        font_body = ImageFont.load_default()
        font_small = ImageFont.load_default()
        font_subtitle = ImageFont.load_default()

    # 3. Resize Chart to match width
    target_w = img_width - 2 * padding
    ratio = target_w / chart_img.width
    target_h = int(chart_img.height * ratio)
    chart_resized = chart_img.resize((target_w, target_h), Image.Resampling.LANCZOS)
    
    # 4. Generate Title Block (Pacing Chart + Metrics)
    # Calculate Metrics from Laps
    total_dist = 0
    total_time = 0 # Moving time
    cad_sum = 0
    hr_sum = 0
    
    for l in laps:
        d_val = float(l.get("total_distance", 0))
        t_val = float(l.get("total_timer_time", 0))
        c_val = float(l.get("avg_cadence", 0))
        h_val = float(l.get("avg_heart_rate", 0) or 0)
        
        total_dist += d_val
        
        # Only add to Move Time if NOT Rest (Consistent with share image metrics)
        is_work = l.get("type", "Work") != "Rest"
        
        if is_work:
             total_time += t_val
        
        if c_val > 0 and is_work:
            cad_sum += (c_val * t_val)
        if h_val > 0 and is_work:
            hr_sum += (h_val * t_val)
    
    # Totals shown in the header span every segment: a turn is still race time,
    # so header distance/time/pace must not exclude it (it read 13.27km/58:13
    # against the 13.32km/58:45 the rest of the report quotes).
    total_dist_all = sum(float(l.get("total_distance", 0) or 0) for l in laps)
    total_time_all = sum(float(l.get("total_timer_time", 0) or 0) for l in laps)

    dist_km = total_dist_all / 1000
    time_min = total_time_all / 60
    avg_spd = total_dist_all / total_time_all if total_time_all > 0 else 0
    avg_pace = calculate_split(avg_spd)
    
    avg_rate = int(cad_sum / total_time) if total_time > 0 else 0
    avg_hr = int(hr_sum / total_time) if total_time > 0 else 0

    # Format Subtitle
    # "ROW | 2026-02-03 | 11.20km | 60.0min | 2:05 | 18spm | 137bpm"
    subtitle_parts = []
    
    session = data.get("session", {})

    # Sport Type (ROW / ERG)
    s_type = "ROW"
    if session.get("sub_sport") == "indoor_rowing":
        s_type = "ERG"
    subtitle_parts.append(s_type)
    
    # Date (Date only)
    ts = session.get("start_time")
    if ts:
        try:
           dt = datetime.datetime.fromisoformat(str(ts))
           date_str = dt.strftime("%Y-%m-%d")
           subtitle_parts.append(date_str)
        except: pass

    subtitle_parts.append(f"{dist_km:.2f}km")
    subtitle_parts.append(_fmt_dur_min(time_min))
    subtitle_parts.append(f"{avg_pace}/500m")
    subtitle_parts.append(f"{avg_rate if avg_rate > 0 else '-'}spm")
    subtitle_parts.append(f"{avg_hr if avg_hr > 0 else '-'}bpm")
        
    subtitle_str = "  •  ".join(subtitle_parts)

    title_height = 125 # Increased for more spacing
    blk_title = Image.new("RGB", (img_width, title_height), bg_color)
    
    # Calculate text width for centering
    sub_w = 0
    if hasattr(font_subtitle, 'getlength'):
        sub_w = font_subtitle.getlength(subtitle_str)
    else:
        sub_w = font_subtitle.getsize(subtitle_str)[0]
    
    sub_x = (img_width - sub_w) / 2
    
    with Pilmoji(blk_title) as pilmoji:
          pilmoji.text((padding, 20), "📈 Pacing Chart", font=font_header, fill=text_color)
          pilmoji.text((sub_x, 85), subtitle_str, font=font_subtitle, fill="#666666")

    # 5. Generate Table Image
    table_height = 80 + len(laps) * 50
    blk_table = Image.new("RGB", (img_width, table_height + 50), bg_color)
    d = ImageDraw.Draw(blk_table)
    
    # Title (Segments)
    with Pilmoji(blk_table) as pilmoji:
        pilmoji.text((padding, 10), "📊 Segments", font=font_header, fill=text_color)
    
    # Headers
    headers = ["#", "Time", "Dist", "Pace", "SPM", "HR", "↓↑", "DPS", "Type"]
    col_widths =     [90, 160, 140, 160, 100, 100, 100, 120, 130]
    
    # Column center positions for centered text
    col_centers = []
    running = padding
    for w in col_widths:
        col_centers.append(running + w // 2)
        running += w

    header_y = 70
    for i, h in enumerate(headers):
        d.text((col_centers[i], header_y), h, font=font_small, fill="#888888", anchor="mm")

    y = header_y + 50

    # Rows
    for i, lap in enumerate(laps):
        num = str(lap.get("lap_number", i+1))
        dur_s = lap.get("total_timer_time", 0)
        m = int(dur_s // 60)
        s = int(dur_s % 60)
        dur_str = f"{m}:{s:02}"
        if dur_s >= 3600:
             h = int(dur_s // 3600)
             m = int((dur_s % 3600) // 60)
             dur_str = f"{h}:{m:02}:{s:02}"

        dist_str = f"{int(round(lap.get('total_distance', 0)))}m"
        pace = str(lap.get("avg_500m_split", "-"))
        spm_val = int(lap.get("avg_cadence", 0))
        spm = str(spm_val) if spm_val > 0 else "-"

        avg_spd = lap.get("avg_speed", 0)
        cad = lap.get("avg_cadence", 0)
        dps = avg_spd / (cad/60) if cad > 0 else 0
        dps_str = f"{dps:.1f}" if dps > 0 else "-"

        l_type = "Work"
        if lap.get("type") == "Rest": l_type = session.get("rest_label") or "Rest"
        else:
             hr_val = lap.get("avg_heart_rate", 0) or 0
             cad_val = int(lap.get("avg_cadence", 0))
             l_type = classify_training_zone(hr_val, cad_val, MAX_HR, RESTING_HR)
             if not l_type: l_type = "Work"
        if lap.get("direction"):
            l_type = lap["direction"] + " " + l_type

        hr_val = int(lap.get("avg_heart_rate", 0) or 0)
        hr_str = str(hr_val) if hr_val > 0 else "-"
        # ↓↑ column: min HR for rest, max HR for work
        is_rest = lap.get("type") == "Rest"
        if is_rest:
            ext_hr = int(lap.get("min_heart_rate") or hr_val or 0)
            ext_str = f"↓{ext_hr}" if ext_hr > 0 else "-"
            spm = "-"
            dps_str = "-"
        else:
            ext_hr = int(lap.get("max_heart_rate") or hr_val or 0)
            ext_str = f"↑{ext_hr}" if ext_hr > 0 else "-"

        row_vals = [num, dur_str, dist_str, pace, spm, hr_str, ext_str, dps_str, l_type]

        if is_rest:
            d.rectangle([(padding, y-10), (img_width-padding, y+35)], fill="#EBEEF2")
            row_text_color = "#999999"
        elif i % 2 == 1:
            d.rectangle([(padding, y-10), (img_width-padding, y+35)], fill="#F8F9FA")
            row_text_color = text_color
        else:
            row_text_color = text_color

        for j, val in enumerate(row_vals):
            d.text((col_centers[j], y + 12), val, font=font_body, fill=row_text_color, anchor="mm")

        y += 50

    # 6. Composite
    # Top: Chart Title (80)
    # Mid: Chart (target_h)
    # Bot: Table (blk_table.height)
    final_h = title_height + target_h + 10 + blk_table.height
    final_img = Image.new("RGB", (img_width, final_h), bg_color)
    
    final_img.paste(blk_title, (0, 0))
    final_img.paste(chart_resized, (padding, title_height))
    final_img.paste(blk_table, (0, title_height + target_h + 10))
    
    # Return buffer
    out_buf = io.BytesIO()
    final_img.save(out_buf, format='PNG')
    out_buf.seek(0)
    return out_buf

if __name__ == "__main__":
    main()

