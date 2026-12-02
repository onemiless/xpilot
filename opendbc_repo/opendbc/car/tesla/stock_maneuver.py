"""OEM start observation; mirrored by Tesla safety, without changing long ownership.

A steering rise at standby is ambiguous. Cruise alone is not a discriminator:
Autopark raises it too. Only a new, positive ordinary AP status can resolve an
observation, within one second of a still-live cruise edge. Expiry grants nothing.
Confirmed manoeuvres require cruise off and 200 ms of fresh NONE before rearming.
"""


class StockManeuver:
  def __init__(self):
    self.candidate = False
    self.confirmed = False
    self.started = 0
    self.cruise = False
    self.cruise_ts = 0
    self.pending = False
    self.pending_ts = 0
    self.steer = False
    self.steer_ts = 0
    self.summon = False
    self.park_request = False
    self.status_ts = 0
    self.clear_since = None

  @property
  def blocked(self):
    return self.candidate or self.confirmed

  def interrupt(self):
    self.pending = False

  def update(self, ts, kind, value, engaged, driver_blocked):
    if driver_blocked:
      self.interrupt()
    if kind == 'steer':
      active = value != 0
      if active and not self.steer and not engaged and not self.blocked:
        self.candidate, self.started = True, ts
      previous_ts = self.steer_ts
      self.steer, self.steer_ts = active, ts
      clear = (self.blocked and not active and not self.cruise and not self.summon and not self.park_request
               and 0 < self.cruise_ts <= ts and ts - self.cruise_ts <= 200_000_000
               and (not self.confirmed or not self.status_ts or 0 < self.status_ts <= ts and ts - self.status_ts <= 1_000_000_000))
      if clear:
        if self.clear_since is None or ts - previous_ts > 60_000_000:
          self.clear_since = ts
        if ts - self.clear_since >= 200_000_000:
          self.candidate = self.confirmed = False
          self.pending = False
      else:
        self.clear_since = None
    elif kind == 'cruise':
      cruise, self.summon, confirmed_summon = value
      if confirmed_summon:
        self.confirmed, self.pending = True, False
      if not cruise:
        self.pending = False
      elif not self.cruise and self.candidate and not self.confirmed:
        self.pending, self.pending_ts = not driver_blocked, ts
      self.cruise, self.cruise_ts = cruise, ts
    elif kind == 'status':
      ap_state, self.park_request = value
      self.status_ts = ts
      if self.park_request:
        self.confirmed, self.pending = True, False
      elif (self.candidate and not self.confirmed and self.pending and self.cruise and ap_state in (3, 4, 5, 6)
            and ts > self.started and 0 <= ts - self.pending_ts <= 1_000_000_000
            and 0 <= ts - self.cruise_ts <= 200_000_000):
        self.candidate, self.pending = False, False
