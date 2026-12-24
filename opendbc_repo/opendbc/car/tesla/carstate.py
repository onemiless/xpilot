import copy
from opendbc.can import CANDefine, CANParser
from opendbc.car import Bus, structs
from opendbc.car.common.conversions import Conversions as CV
from opendbc.car.interfaces import CarStateBase
from opendbc.car.tesla.stock_maneuver import StockManeuver
from opendbc.car.tesla.values import DBC, CANBUS, GEAR_MAP, STEER_THRESHOLD, TeslaFlags

from opendbc.sunnypilot.car.tesla.carstate_ext import CarStateExt
from opendbc.sunnypilot.car.tesla.values import TeslaFlagsSP, TeslaSafetyFlagsSP

PARK_STATES = ("STARTED", "ACTIVE", "COMPLETE", "PAUSED", "RESUMED", "SELFPARK_STARTED")

ButtonType = structs.CarState.ButtonEvent.Type


class CarState(CarStateBase, CarStateExt):
  def __init__(self, CP, CP_SP):
    CarStateBase.__init__(self, CP, CP_SP)
    CarStateExt.__init__(self, CP, CP_SP)
    self.can_define = CANDefine(DBC[CP.carFingerprint][Bus.party])
    self.shifter_values = self.can_define.dv["DI_systemStatus"]["DI_gear"]

    self.autopark = False
    self.autopark_prev = False
    self.cruise_enabled_prev = False
    self.stock_maneuver = StockManeuver()
    self.op_engaged = False
    self.maneuver_times = {'steer': 0, 'cruise': 0, 'status': 0}
    self.maneuver_status_counter = None

    self.hands_on_level = 0
    self.das_control = None
    self.stock_acc_off = False
    self.stock_steer_counter = self.stock_eac_counter = 0
    self.ap_state = 0
    self.stalk_down = self.scroll_down = False
    self.last_pull = None
    self.debounce_start = None
    self.op_cruise_latched = False
    self.await_cruise_off = False
    self.eap_handoff_until = 0
    self.eap_handoff_disengaging = False
    self.eap_seen = self.eap_override = False
    self.eap_exit_start = None
    self.eap_exit_cancel_tacc = False

  @property
  def coexist(self):
    # The stock.ap plugin sets its safety bit after CI construction.
    return bool(self.CP_SP.flags & TeslaFlagsSP.EAP_COEXIST and not self.CP_SP.safetyParam & TeslaSafetyFlagsSP.STOCK_AP)

  def _coexist_cruise(self, ret, party, vehicle, cruise_enabled):
    now = party._last_update_nanos
    steer = party.vl["DAS_steeringControl"]
    self.stock_steer_counter = int(steer["DAS_steeringControlCounter"])
    self.stock_eac_counter = int(party.vl["APS_eacMonitor"]["APS_eacMonitorCounter"])
    acc_ts = party.ts_nanos["DAS_control"]["DAS_accState"]
    self.stock_acc_off = 0 < acc_ts <= now and now - acc_ts <= 150_000_000 and party.vl["DAS_control"]["DAS_accState"] == 0
    stock_ap = self.ap_state in (3, 4, 5, 6, 8)
    ret.stockLkas = self.stock_maneuver.steer or stock_ap
    blocked = self.stock_maneuver.blocked or self.autopark
    stock = blocked or ret.stockLkas
    down = self.stalk_down
    if vehicle is not None:
      # Only mux 1 contains the right switch. Mux 0 must not create a release.
      switches = vehicle.vl_all.get("VCLEFT_switchStatus", {})
      for mux, pressed in zip(switches.get("VCLEFT_switchStatusIndex", ()), switches.get("VCLEFT_swcRightPressed", ()), strict=True):
        if mux == 1:
          self.scroll_down = pressed == 2
      down = self.scroll_down or vehicle.vl.get("SCCM_rightStalk", {}).get("SCCM_rightStalkStatus", 0) in (3, 4)
    if down and not self.stalk_down and not stock:
      if self.last_pull is not None and 0 <= now - self.last_pull <= 600_000_000:
        if self.op_engaged or self.op_cruise_latched:
          self.eap_handoff_until = now + 2_500_000_000
        elif self.debounce_start is not None:
          self.debounce_start = now
        self.last_pull = None
      else:
        self.last_pull = now
    self.stalk_down = down
    self.eap_handoff_disengaging = now < self.eap_handoff_until and not stock
    self.eap_exit_cancel_tacc = False
    if stock or self.eap_handoff_disengaging:
      self.last_pull = None
      self.await_cruise_off = cruise_enabled
    if not cruise_enabled:
      self.await_cruise_off = False
    if not cruise_enabled or self.autopark or self.stock_maneuver.confirmed or ret.brakePressed:
      self.eap_seen = self.eap_override = False
      self.eap_exit_start = None
    elif stock_ap or self.stock_maneuver.steer:
      self.eap_seen |= stock_ap
      self.eap_override |= self.eap_seen and (ret.steeringPressed or ret.steeringDisengage)
      self.eap_exit_start = None
    elif self.eap_seen and not blocked:
      if self.eap_exit_start is None:
        self.eap_exit_start = now
      self.eap_override |= ret.steeringPressed or ret.steeringDisengage
      self.eap_exit_cancel_tacc = (self.eap_override and not self.stock_acc_off and not ret.gasPressed
                                   and 120_000_000 <= now - self.eap_exit_start <= 1_000_000_000)

    # Rising steerDisengage already exits both SP and MADS. Keep the no-entry
    # gate independent of plugin filtering of invalidLkasSetting.
    ret.steeringDisengage |= stock or self.eap_handoff_disengaging
    ret.invalidLkasSetting = ret.stockLkas or self.eap_handoff_disengaging
    if not self.op_cruise_latched and cruise_enabled and ret.brakePressed and not ret.standstill:
      self.await_cruise_off = True
    if not cruise_enabled or stock or self.eap_handoff_disengaging or self.await_cruise_off:
      self.op_cruise_latched = False
      self.debounce_start = None
    elif not self.op_cruise_latched:
      if self.debounce_start is None:
        self.debounce_start = now
      if (self.stock_acc_off and self.ap_state != 2) or now - self.debounce_start >= 400_000_000:
        self.op_cruise_latched = True
        self.debounce_start = None
    ret.cruiseState.enabled = self.op_cruise_latched
    ret.cruiseState.available |= self.debounce_start is not None or self.op_cruise_latched

  def update_autopark_state(self, autopark_state: str, cruise_enabled: bool):
    autopark_now = autopark_state in PARK_STATES
    if autopark_now and (self.coexist or (not self.autopark_prev and not self.cruise_enabled_prev)):
      self.autopark = True
    if not autopark_now:
      self.autopark = False
    self.autopark_prev = autopark_now
    self.cruise_enabled_prev = cruise_enabled

  def update(self, can_parsers) -> tuple[structs.CarState, structs.CarStateSP]:
    cp_party = can_parsers[Bus.party]
    cp_ap_party = can_parsers[Bus.ap_party]
    ret = structs.CarState()
    ret_sp = structs.CarStateSP()

    # Vehicle speed
    ret.vEgoRaw = cp_party.vl["DI_speed"]["DI_vehicleSpeed"] * CV.KPH_TO_MS
    ret.vEgo, ret.aEgo = self.update_speed_kf(ret.vEgoRaw)

    # Gas pedal
    ret.gasPressed = cp_party.vl["DI_systemStatus"]["DI_accelPedalPos"] > 0

    # Brake pedal
    ret.brakePressed = cp_party.vl["ESP_status"]["ESP_driverBrakeApply"] == 2

    # Steering wheel
    epas_status = cp_party.vl["EPAS3S_sysStatus"]
    self.hands_on_level = epas_status["EPAS3S_handsOnLevel"]
    ret.steeringAngleDeg = -epas_status["EPAS3S_internalSAS"]
    ret.steeringRateDeg = -cp_ap_party.vl["SCCM_steeringAngleSensor"]["SCCM_steeringAngleSpeed"]
    ret.steeringTorque = -epas_status["EPAS3S_torsionBarTorque"]

    # stock handsOnLevel uses >0.5 for 0.25s, but is too slow
    ret.steeringPressed = self.update_steering_pressed(abs(ret.steeringTorque) > STEER_THRESHOLD, 5)

    eac_status = self.can_define.dv["EPAS3S_sysStatus"]["EPAS3S_eacStatus"].get(int(epas_status["EPAS3S_eacStatus"]), None)
    ret.steerFaultPermanent = eac_status == "EAC_FAULT"
    ret.steerFaultTemporary = eac_status == "EAC_INHIBITED"

    # FSD disengages using union of handsOnLevel (slow overrides) and high angle rate faults (fast overrides, high speed)
    eac_error_code = self.can_define.dv["EPAS3S_sysStatus"]["EPAS3S_eacErrorCode"].get(int(epas_status["EPAS3S_eacErrorCode"]), None)
    ret.steeringDisengage = self.hands_on_level >= 3 or (eac_status == "EAC_INHIBITED" and
                                                         eac_error_code == "EAC_ERROR_HIGH_ANGLE_RATE_SAFETY")

    # Cruise state
    cruise_state = self.can_define.dv["DI_state"]["DI_cruiseState"].get(int(cp_party.vl["DI_state"]["DI_cruiseState"]), None)
    speed_units = self.can_define.dv["DI_state"]["DI_speedUnits"].get(int(cp_party.vl["DI_state"]["DI_speedUnits"]), None)

    autopark_state = self.can_define.dv["DI_state"]["DI_autoparkState"].get(int(cp_party.vl["DI_state"]["DI_autoparkState"]), None)
    cruise_enabled = cruise_state in ("ENABLED", "STANDSTILL", "OVERRIDE", "PRE_FAULT", "PRE_CANCEL")
    self.update_autopark_state(autopark_state, cruise_enabled)

    # Process only new, validated parser samples, in their CAN time order.
    # Retain a deferred cruise edge while observing; never block its sole edge
    # with blockPcmEnable then silently drop the driver request (PR6).
    status = cp_ap_party.vl['DAS_status']
    steering_control = cp_ap_party.vl['DAS_steeringControl']
    updates = (
      (cp_ap_party.ts_nanos['DAS_steeringControl']['DAS_steeringControlType'], 'steer',
       steering_control['DAS_steeringControlType']),
      (cp_party.ts_nanos['DI_state']['DI_cruiseState'], 'cruise',
       (cruise_enabled, autopark_state in PARK_STATES, self.autopark)),
      (cp_ap_party.ts_nanos['DAS_status']['DAS_autopilotState'], 'status',
       (status['DAS_autopilotState'], bool(status['DAS_autoparkWaitingForBrake']))),
    )
    driver_blocked = ret.gasPressed or ret.brakePressed
    if driver_blocked:
      self.stock_maneuver.interrupt()
    for ts, kind, value in sorted(updates):
      if ts > self.maneuver_times[kind]:
        self.maneuver_times[kind] = ts
        if kind == 'status':
          counter = int(status['DAS_statusCounter'])
          valid = self.maneuver_status_counter is None or counter == (self.maneuver_status_counter + 1) % 16
          self.maneuver_status_counter = counter
          if not valid:
            continue
          self.ap_state = int(status["DAS_autopilotState"])
        engaged = self.op_engaged or self.out.cruiseState.enabled
        if self.coexist:
          # A known AP session is not a new ambiguous parking rise.
          engaged |= self.stock_maneuver.cruise or self.ap_state in (3, 4, 5, 6, 8)
        self.stock_maneuver.update(ts, kind, value, engaged, driver_blocked)
    if not self.coexist:
      ret.steeringDisengage |= self.stock_maneuver.blocked

    # Match panda safety cruise engaged logic
    ret.cruiseState.enabled = cruise_enabled and not self.autopark and not self.stock_maneuver.blocked
    if speed_units == "KPH":
      ret.cruiseState.speed = max(cp_party.vl["DI_state"]["DI_digitalSpeed"] * CV.KPH_TO_MS, 1e-3)
    elif speed_units == "MPH":
      ret.cruiseState.speed = max(cp_party.vl["DI_state"]["DI_digitalSpeed"] * CV.MPH_TO_MS, 1e-3)
    ret.cruiseState.available = cruise_state == "STANDBY" or ret.cruiseState.enabled
    ret.cruiseState.standstill = False  # This needs to be false, since we can resume from stop without sending anything special
    ret.standstill = cp_party.vl["ESP_B"]["ESP_vehicleStandstillSts"] == 1
    ret.accFaulted = cruise_state == "FAULT"

    # Gear
    ret.gearShifter = GEAR_MAP[self.can_define.dv["DI_systemStatus"]["DI_gear"].get(int(cp_party.vl["DI_systemStatus"]["DI_gear"]), "DI_GEAR_INVALID")]

    # Doors
    ret.doorOpen = cp_party.vl["UI_warning"]["anyDoorOpen"] == 1

    # Blinkers
    ret.leftBlinker = cp_party.vl["UI_warning"]["leftBlinkerBlinking"] in (1, 2)
    ret.rightBlinker = cp_party.vl["UI_warning"]["rightBlinkerBlinking"] in (1, 2)

    # Seatbelt
    ret.seatbeltUnlatched = cp_party.vl["UI_warning"]["buckleStatus"] != 1

    # Blindspot
    ret.leftBlindspot = cp_ap_party.vl["DAS_status"]["DAS_blindSpotRearLeft"] != 0
    ret.rightBlindspot = cp_ap_party.vl["DAS_status"]["DAS_blindSpotRearRight"] != 0

    # AEB
    ret.stockAeb = cp_ap_party.vl["DAS_control"]["DAS_aebEvent"] == 1

    # LKAS
    ret.stockLkas = cp_ap_party.vl["DAS_steeringControl"]["DAS_steeringControlType"] == 2  # LANE_KEEP_ASSIST

    # Stock Autosteer should be off (includes FSD)
    # TODO: find for TESLA_MODEL_X and HW2.5 vehicles
    if self.coexist:
      ret.cruiseState.available = cruise_state == "STANDBY"
      self._coexist_cruise(ret, cp_ap_party, can_parsers.get(Bus.adas), cruise_enabled)
    elif not (self.CP.flags & TeslaFlags.MISSING_DAS_SETTINGS):
      ret.invalidLkasSetting = cp_ap_party.vl["DAS_settings"]["DAS_autosteerEnabled"] != 0

    # Buttons # ToDo: add Gap adjust button

    # Messages needed by carcontroller
    self.das_control = copy.copy(cp_ap_party.vl["DAS_control"])

    CarStateExt.update(self, ret, ret_sp, can_parsers)

    return ret, ret_sp

  @staticmethod
  def get_can_parsers(CP, CP_SP):
    extra = CarStateExt.get_parser(CP, CP_SP)
    optional = []
    if CP_SP.flags & TeslaFlagsSP.EAP_COEXIST:
      optional = [("APS_eacMonitor", float("nan"))]
      # Neither input is mandatory, even on a harness without UI_status2.
      messages = [("SCCM_rightStalk", float("nan")), ("VCLEFT_switchStatus", float("nan"))]
      extra[Bus.adas] = CANParser(DBC[CP.carFingerprint][Bus.adas], messages, CANBUS.vehicle)
    return {
      Bus.party: CANParser(DBC[CP.carFingerprint][Bus.party], [], CANBUS.party),
      Bus.ap_party: CANParser(DBC[CP.carFingerprint][Bus.party], optional, CANBUS.autopilot_party),
      **extra,
    }
