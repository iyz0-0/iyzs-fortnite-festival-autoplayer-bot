"""Keeps the chart's clock lined up with the song actually playing.

Fortnite never says where a song is up to. iyz works it out by matching the notes the screen
reader spots against the chart, or from the player pressing the first-note key. Once it is
engaged the chart does the playing, and every note spotted on screen nudges the clock back
into line if it wanders.
"""

import threading
from collections import deque
import numpy as np

from common import mmss

RECAPTURE_REACH = 1.0  # seconds the screen may move a first-note sync in one jump, if the chart slips mid song


class Aligner:
    def __init__(self, song_chart, tolerance_s=0.05):
        self.window = tolerance_s
        self.finish = song_chart["last_end"]
        # each lane's note times, padded at both ends so a nearest note lookup always has two sides
        self.per_lane = []
        for ln in range(5):
            stamps = sorted(onset for onset, its_lane, sustain_s in song_chart["notes"] if its_lane == ln)
            self.per_lane.append(np.array([-1e9] + stamps + [1e9]))
        self.onsets = np.array(sorted(set(onset for onset, ln, sustain_s in song_chart["notes"])))
        self.guard = threading.RLock()
        self.generation = 0
        self.live_since = 0.0
        self.notices = deque()  # lines for the console, collected with drain_notices
        self.restart()

    def restart(self, hint_list="opening"):
        with self.guard:
            self.spotted = deque(maxlen=40)
            self.pairs = deque(maxlen=32)
            self.verdicts = deque(maxlen=10)
            self.last_pair = [None] * 5
            self.last_spot = 0.0
            self.early_spots = []  # the first handful of spots since the last restart
            self.tried_with = 0
            self.engaged = False
            self.by_hand = False  # the first-note key set the clock, so the press is in charge until the song ends or the key is used again
            self.replay_floor = None  # just under the first note, so the player still hits a note whose moment has only just gone by
            self.hand_shift = 0.0  # what the per-song jump keys have added up to
            self.spots_total = 0  # since the first-note key: notes spotted on screen, and how many agreed with the chart
            self.spots_matched = 0
            self.told_blind = False
            self.fit_params = (0.0, 0.0, 0.0)  # (base shift, slope, pivot) of the line from song time to wall time
            # (lowest, highest, closest to) for where the first spotted note can sit in the song. songs repeat
            # themselves a lot, so this stops it settling on the wrong chorus
            self.hints = [self.opening_hint()] if hint_list == "opening" else (hint_list or [])
            self.generation += 1

    def opening_hint(self):
        # a closest-to of None means go with the earliest place that fits
        return (-1e9, self.onsets[0] + 20, None)

    def drop_lock(self, keep_recent=False, hint_list=None):
        with self.guard:
            kept_spots = list(self.spotted)[-12:] if keep_recent else []
            self.restart(hint_list)
            self.spotted.extend(kept_spots)
            self.early_spots = [spot_t for spot_t, ln in kept_spots]

    # the clock is a straight line: wall = base + song + slope * (song - pivot)
    # drift exists because CHOpt prints whole-number tempos, so the chart creeps ahead of or behind the music
    def to_wall(self, song_s):
        base, slope, pivot = self.fit_params
        return base + song_s + slope * (song_s - pivot)

    def to_song(self, clock_s):
        base, slope, pivot = self.fit_params
        return (clock_s - base + slope * pivot) / (1 + slope)

    def _closest(self, ln, song_s):
        stamps = self.per_lane[ln]
        pos = int(np.searchsorted(stamps, song_s))
        return stamps[pos] if stamps[pos] - song_s < song_s - stamps[pos - 1] else stamps[pos - 1]

    def _scores(self, trial_offsets, pool):
        """How many of the spots line up with a chart note, for every candidate offset at once."""
        tally = np.zeros(trial_offsets.size, dtype=np.int32)
        for spot_t, ln in pool:
            stamps = self.per_lane[ln]
            song_s = spot_t - trial_offsets
            pos = np.searchsorted(stamps, song_s)
            miss_by = np.minimum(stamps[pos] - song_s, song_s - stamps[pos - 1])
            tally += miss_by <= self.window
        return tally

    def _pair_up(self, pool, base):
        """Record every spot that sits on a chart note under this offset, ready for refit."""
        for spot_t, ln in pool:
            song_s = spot_t - base
            closest_note = self._closest(ln, song_s)
            if abs(song_s - closest_note) <= self.window and self.last_pair[ln] != closest_note:
                self.last_pair[ln] = closest_note
                self.pairs.append((float(closest_note), spot_t - float(closest_note)))

    def anchor_first_note(self, clock_s):
        """The first-note key: the chart's first note happens right now, and everything after it follows on."""
        with self.guard:
            self.restart()
            opener = float(self.onsets[0])
            self.fit_params = (clock_s - opener, 0.0, 0.0)
            self.engaged = True
            self.by_hand = True
            self.replay_floor = opener - 0.001
            self.live_since = clock_s
            return opener

    def hand_nudge(self, secs):
        """The per-song jump keys. Negative plays the notes sooner. Lasts for this song only."""
        with self.guard:
            base, slope, pivot = self.fit_params
            self.fit_params = (base + secs, slope, pivot)
            self.hand_shift += secs
            # forget the old pairings, otherwise the next refit would drag it straight back
            self.pairs.clear()
            self.last_pair = [None] * 5
            self.verdicts.clear()
            self.generation += 1  # tells the player to find its place again
            return self.hand_shift

    def drain_notices(self):
        with self.guard:
            out = list(self.notices)
            self.notices.clear()
            return out

    def recapture(self, clock_s):
        """After a first-note sync, the screen keeps disagreeing with the chart: it slipped, or a tempo change was
        misread. Find where the latest spotted notes fit, near where the clock is now, and carry on from there."""
        pool = [spot for spot in self.spotted if clock_s - spot[0] < 6][-8:]  # mostly the ones since it went wrong
        if len(pool) < 6:
            return
        now_offset = clock_s - self.to_song(clock_s)
        trial_offsets = np.unique(np.round(np.concatenate([spot_t - self.per_lane[ln][1:-1] for spot_t, ln in pool[-4:]]), 3))
        trial_offsets = trial_offsets[np.abs(trial_offsets - now_offset) <= RECAPTURE_REACH]
        if not trial_offsets.size:
            return
        tally = self._scores(trial_offsets, pool)
        peak = int(tally.max())
        if peak < max(6, 0.7 * len(pool)):
            return
        near_best = tally >= peak - 1
        winner = float(trial_offsets[near_best][np.argmin(np.abs(trial_offsets[near_best] - now_offset))])
        if np.any(near_best & (np.abs(trial_offsets - winner) > 0.15)) or abs(winner - now_offset) <= self.window:
            return  # either more than one place fits, or it's already near enough for the normal fine tuning
        self.fit_params = (winner, 0.0, 0.0)
        self.pairs.clear()
        self.last_pair = [None] * 5
        self._pair_up(pool, winner)
        self.refit()
        self.verdicts.clear()
        self.generation += 1  # the player jumps to the right note
        moved_ms = (winner - now_offset) * 1000
        self.notices.append(f"Re-locked onto the highway at {mmss(self.to_song(clock_s))}: the chart had slipped {abs(moved_ms):.0f} ms {'ahead' if moved_ms > 0 else 'behind'}")

    def mark_live(self, clock_s):
        self.live_since = clock_s

    def note_spotted(self, clock_s, ln):
        with self.guard:
            self.last_spot = clock_s
            self.spotted.append((clock_s, ln))
            if not self.engaged:
                if len(self.early_spots) < 12:
                    self.early_spots.append(clock_s)
                return
            closest_note = self._closest(ln, self.to_song(clock_s))
            if self.by_hand:
                self.spots_total += 1
            if abs(clock_s - self.to_wall(closest_note)) > self.window:
                self.verdicts.append(False)
                if self.by_hand and len(self.verdicts) >= 6 and sum(list(self.verdicts)[-6:]) <= 2:
                    self.recapture(clock_s)
                return
            self.verdicts.append(True)
            if self.by_hand:
                self.spots_matched += 1
            if self.last_pair[ln] == closest_note:
                return
            self.last_pair[ln] = closest_note
            self.pairs.append((float(closest_note), clock_s - float(closest_note)))
            self.refit()

    def refit(self):
        stamps = np.array([pair[0] for pair in self.pairs])
        lags = np.array([pair[1] for pair in self.pairs])
        slope = 0.0
        if len(stamps) >= 10 and stamps[-1] - stamps[0] >= 3:
            lo_i, hi_i = np.triu_indices(len(stamps), 1)
            apart = stamps[hi_i] - stamps[lo_i]
            wide_enough = apart > 0.5
            if wide_enough.any():
                slope = float(np.clip(np.median((lags[hi_i] - lags[lo_i])[wide_enough] / apart[wide_enough]), -0.01, 0.01))
        pivot = float(stamps[-1])
        self.fit_params = (float(np.median(lags - slope * (stamps - pivot))), slope, pivot)

    def try_engage(self, clock_s):
        """Line the chart up from the notes spotted so far. True once it has."""
        with self.guard:
            if self.engaged:
                return False
            pool = [spot for spot in self.spotted if clock_s - spot[0] < 8]
            if len(pool) < 6 or len(pool) == self.tried_with:
                return False
            self.tried_with = len(pool)

            # every offset that would put one of the first few spots exactly on a chart note
            trial_offsets = np.unique(np.round(np.concatenate([spot_t - self.per_lane[ln][1:-1] for spot_t, ln in pool[:4]]), 3))
            if not trial_offsets.size:
                return False
            tally = self._scores(trial_offsets, pool)

            required = max(6, 0.6 * len(pool))
            # the first genuine note: a spot followed by two more soon after, so one stray false hit can't start it
            opener = next((self.early_spots[pos] for pos in range(len(self.early_spots) - 2) if self.early_spots[pos + 2] - self.early_spots[pos] <= 1.5), None)
            picks = []
            if opener is not None:
                opener_song = opener - trial_offsets
                for lo, hi, aim in self.hints:
                    # the song-start hint only counts if autoplay was on a moment before that first note; otherwise it was switched on mid song
                    if aim is None and opener - self.live_since < 1.5:
                        continue
                    in_window = (opener_song >= lo) & (opener_song <= hi) & (tally >= required)
                    if not in_window.any():
                        continue
                    in_window &= tally >= tally[in_window].max() - 1
                    if aim is None:
                        in_window &= tally == tally[in_window].max()
                        idx = np.flatnonzero(in_window)[np.argmax(trial_offsets[in_window])]  # the earliest place in the song
                    else:
                        # repeats near where it stopped may fit as well, so wait for more notes before choosing the closest
                        idx = np.flatnonzero(in_window)[np.argmin(np.abs(opener_song[in_window] - aim))]
                        if np.any(in_window & (np.abs(trial_offsets - trial_offsets[idx]) > 0.15)) and len(pool) < 20:
                            return False
                    picks.append((int(tally[idx]), float(trial_offsets[idx])))
            # on a tie the first hint wins
            winner = max(picks, key=lambda choice: choice[0])[1] if picks else None
            if winner is None:
                peak = int(tally.max())
                if peak < required:
                    return False
                # no clue where in the song this is, so only engage when one place clearly beats the rest
                winner = float(trial_offsets[tally == peak].max())
                if np.any((tally >= peak - 1) & (np.abs(trial_offsets - winner) > 0.15)):
                    return False

            self.engaged = True
            self.fit_params = (winner, 0.0, 0.0)
            self._pair_up(pool, winner)
            self.refit()
            self.spotted.clear()
            self.generation += 1
            return True

    def review(self, clock_s, is_live):
        """Regular check from the main loop. Returns a reason when it lets go of the song, otherwise None."""
        with self.guard:
            if not self.engaged:
                return None
            if self.to_song(clock_s) > self.finish + 3:
                if self.by_hand:
                    self.notices.append(f"Highway check for this song: {self.spots_matched} of {self.spots_total} notes seen lined up with the chart" if self.spots_total
                                        else "The highway check saw no notes at all this song, so drift could not be corrected")
                self.restart()
                return "Song over"
            if not self.by_hand and len(self.verdicts) >= 10 and sum(self.verdicts) < 0.5 * len(self.verdicts):
                self.drop_lock(keep_recent=True)
                return "Lost track of the highway"
            if self.by_hand and is_live and not self.told_blind and self.spots_total == 0 and self.to_song(clock_s) > float(self.onsets[0]) + 4:
                self.told_blind = True
                self.notices.append("No notes visible on screen, so timing comes only from your first-note press and drift can't be corrected")
            silent_from = max(self.last_spot, self.live_since)
            if is_live and not self.by_hand and clock_s - silent_from > 1.5:
                # notes should have scrolled past by now but none were spotted: paused, or the song restarted
                look_from = self.to_song(silent_from) + 0.2
                expected_count = np.count_nonzero((self.onsets > look_from) & (self.onsets < self.to_song(clock_s)))
                if expected_count >= 6:
                    # most likely a pause, so look for it again close to where it stopped
                    halted_at = self.to_song(silent_from)
                    self.drop_lock(hint_list=[(halted_at - 15, halted_at + 5, halted_at), self.opening_hint()])
                    return "Highway went quiet"
            return None
