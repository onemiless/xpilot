#!/usr/bin/env python3
"""Autopark regression matrix, written before the implementation.

AP1: fully disengaged OP sends occupancy frames or blocks OEM 488/27D/2B9.
AP2: an OEM steering rise followed by cruise (also seen in parking) enables OP.
AP3: ordinary AP confirmation loses the deferred cruise edge (PR6 regression).
AP4: MADS then longitudinal, TACC, or standstill engagement stops working.
AP5: latInactive gaps starve EPAS while OP/MADS remains engaged (PR4 regression).
AP6: confirmed parking/Summon allows host TX, or ends in automatic re-engagement.
AP7: stale/bad status or a timeout is treated as permission to take over.
AP8: brake/cancel during observation leaves a delayed enable armed.
AP9: normal OP+AP loses either OP axis or AEB/long-owner/cancel safeguards.
AP10: a permission drop while the host is still engaged becomes an OEM takeover.
AP11: MADS-only SP ownership blocks OEM long while the host waits for primary
      engagement before sending anything (17:04 real-route bootstrap deadlock).
AP12: neutral readiness actuates stale accel, survives brake/gear/CAN/AEB/parking
      vetoes, or sends while fully disengaged, stock-owned, or not long-capable.

These are deterministic production CarInterface/controller + real libsafety
checks, not a successful parking manoeuvre or a vehicle deployment.
"""
from collections import Counter
import unittest

from opendbc.car.carlog import carlog
from opendbc.car.structs import CarControl, CarControlSP, CarParams, CarParamsSP
from opendbc.car.tesla.interface import CarInterface
from opendbc.car.tesla.values import CAR
from opendbc.can import CANPacker
from opendbc.safety.tests.libsafety import libsafety_py as lib

OWNED = {0x488, 0x27D, 0x2B9}
lib.ffi.cdef('extern bool heartbeat_engaged;')
carlog.disabled = True  # Sparse scheduling here deliberately does not model CAN liveness.


class Drive:
  def __init__(self, fsd14=False, legacy=False):
    self.cp = CarInterface.get_non_essential_params(CAR.TESLA_MODEL_Y)
    self.cp.openpilotLongitudinalControl = True
    self.cp.flags = 2 if fsd14 else 0
    self.ci = CarInterface(self.cp, CarParamsSP())
    self.s = lib.libsafety
    self.s.set_safety_hooks(CarParams.SafetyModel.tesla, 3 if fsd14 else 1)
    self.s.init_tests()
    self.s.heartbeat_engaged = False
    self.packer = CANPacker('tesla_model3_party')
    self.last_applied = None
    self.now = 1_000_000_000
    self.ci.CS.das_control_mono_time = 0
    self.cc = CarControl()
    self.cc_sp = CarControlSP(longOwner='sp', longOwnerAvailable=not legacy, longOwnerRequest=255)
    self.last_state = None
    self.forwarded = []
    self.raw_cruise = 0
    self.steer_type = 0
    self.park = 1
    self.ap_state = 1
    self.park_request = 0
    self.speed = 0
    self.brake = 0
    self.peers()

  def advance(self, ms):
    self.now += ms * 1_000_000
    self.s.set_timer((self.now // 1000) & 0xffffffff)

  def feed(self, name, values, bus=0, bad=False, available=True):
    self.advance(1)  # Distinct receive instants, including consecutive same-ID samples.
    addr, data, bus = self.packer.make_can_msg(name, bus, values)
    if bad:
      data = data[:-1] + bytes([data[-1] ^ 1])
    self.s.set_timer((self.now // 1000) & 0xffffffff)
    packet = lib.make_CANPacket(addr, bus, data)
    valid = lib.ffi.new('bool *')
    fwd = self.s.safety_rx_fwd_hook(packet, valid, available)
    if fwd == 0 and addr in OWNED:
      self.forwarded.append((self.now, addr, data))
    self.last_state, _ = self.ci.update([(self.now, [(addr, data, bus)])])
    if addr == 0x2B9 and bus == 2:
      self.ci.CS.das_control_mono_time = self.now
    return fwd, bool(valid[0])

  def peers(self):
    for name, values in (
      ('DI_speed', {'DI_vehicleSpeed': self.speed}),
      ('ESP_B', {'ESP_vehicleSpeed': self.speed, 'ESP_wheelSpeedsQF': 1,
                 'ESP_vehicleStandstillSts': int(self.speed == 0)}),
      ('EPAS3S_sysStatus', {'EPAS3S_eacStatus': 1}),
      ('DI_systemStatus', {}), ('ESP_status', {'ESP_driverBrakeApply': 2 if self.brake else 1}),
      ('UI_warning', {'buckleStatus': 1}),
    ):
      self.feed(name, values)
    self.di()
    self.steer()
    self.long()
    self.status()

  def di(self, cruise=None, park=None):
    if cruise is not None:
      self.raw_cruise = cruise
    if park is not None:
      self.park = park
    return self.feed('DI_state', {'DI_cruiseState': self.raw_cruise, 'DI_autoparkState': self.park})

  def steer(self, kind=None):
    if kind is not None:
      self.steer_type = kind
    return self.feed('DAS_steeringControl', {'DAS_steeringControlType': self.steer_type}, 2)

  def status(self, ap=None, request=None, **kwargs):
    if ap is not None:
      self.ap_state = ap
    if request is not None:
      self.park_request = request
    return self.feed('DAS_status', {'DAS_autopilotState': self.ap_state,
                                  'DAS_autoparkWaitingForBrake': self.park_request}, 2, **kwargs)

  def long(self, **kwargs):
    return self.feed('DAS_control', {'DAS_accState': 4, **kwargs}, 2)

  def control(self, enabled=False, mads=False, lat=False, long=False, cancel=False):
    self.cc.enabled, self.cc.latActive, self.cc.longActive = enabled, lat, long
    self.cc.cruiseControl.cancel = cancel
    self.cc_sp.mads.enabled = mads
    self.last_applied, frames = self.ci.apply(self.cc.as_reader(), self.cc_sp, self.now)
    return frames

  def owner(self):
    buf = lib.ffi.new('uint8_t[8]')
    self.s.test_long_snapshot(buf)
    return tuple(buf)


class TestAutopark(unittest.TestCase):
  def test_AP1_idle_host_and_both_firmware_routes(self):
    for legacy in (False, True):
      d = Drive(legacy=legacy)
      frames = []
      for _ in range(20):
        d.advance(10)
        frames += d.control()
      self.assertFalse([f for f in frames if f[0] in OWNED], 'AP1: idle host still occupies OEM controls')
      for name, values in (('DAS_steeringControl', {}), ('APS_eacMonitor', {}), ('DAS_control', {})):
        self.assertEqual(d.feed(name, values, 2)[0], 0, f'AP1: idle {name} blocked')
      self.assertEqual(d.owner()[1], 1, 'initial SP owner must remain intact')

  def test_AP2_failed_parking_start_without_bit26(self):
    for fsd in (False, True):
      d = Drive(fsd14=fsd)
      d.steer(2 if fsd else 1)
      # PR5's cruise-within-500ms condition also occurs during Autopark.
      d.advance(60)
      d.di(2)
      for _ in range(310):
        d.advance(20)
        self.assertEqual(d.steer()[0], 0)
        self.assertEqual(d.long()[0], 0)
        d.di()
        d.status(1, 0)
        self.assertFalse(d.last_state.cruiseState.enabled, 'parking must not become an OP enable')
        self.assertFalse(d.s.get_controls_allowed())
        self.assertFalse(d.control())
      self.assertEqual(len([f for f in d.forwarded if f[1] == 0x488]), 312)

  def test_AP3_normal_AP_retains_one_deferred_enable(self):
    for delay in (20, 100, 500, 900):
      d = Drive()
      d.steer(1)
      d.advance(50)
      d.di(2)
      self.assertFalse(d.last_state.cruiseState.enabled)
      self.assertFalse(d.s.get_controls_allowed())
      d.advance(delay)
      d.di()  # DI_state continues at 10 Hz while the 2 Hz AP status is pending.
      d.status(3)
      self.assertTrue(d.last_state.cruiseState.enabled, 'PR6: ordinary AP lost longitudinal enable')
      self.assertTrue(d.s.get_controls_allowed())
      self.assertEqual(d.owner()[1], 1)
      counts = Counter()
      for _ in range(100):
        d.advance(10)
        if _ % 2 == 0:
          self.assertEqual(d.steer()[0], -1)
        if _ % 4 == 0:
          self.assertEqual(d.long()[0], -1)
        if _ % 10 == 0:
          d.di()
        if _ % 50 == 0:
          d.status()
        frames = d.control(True, True, True, True)
        counts.update(f[0] for f in frames)
        for addr, data, bus in frames:
          self.assertTrue(d.s.safety_tx_hook(lib.make_CANPacket(addr, bus, data)), hex(addr))
      self.assertEqual(counts[0x488], 50)
      self.assertEqual(counts[0x27D], 10)
      self.assertGreaterEqual(counts[0x2B9], 25)

  def test_AP4_TACC_MADS_and_standstill_longitudinal(self):
    for mads in (False, True):
      d = Drive()
      d.control(mads=mads)
      if mads:
        d.s.set_controls_allowed_lateral(True)
        d.steer(1)
      d.di(2)
      self.assertTrue(d.last_state.cruiseState.enabled)
      self.assertTrue(d.s.get_controls_allowed())
      self.assertEqual(d.owner()[1], 1)
      frames = []
      for _ in range(10):
        d.advance(10)
        frames += d.control(True, True, True, True)
      self.assertIn(0x2B9, [f[0] for f in frames])

  def test_AP5_MADS_and_engaged_inactive_gaps(self):
    for enabled, mads in ((True, False), (False, True)):
      d = Drive()
      frames = []
      for _ in range(300):
        d.advance(10)
        frames += d.control(enabled, mads, False, False)
      self.assertEqual(Counter(f[0] for f in frames)[0x488], 150)
      self.assertTrue(all(f[1][2] >> 5 == 0 for f in frames if f[0] == 0x488))

  def test_AP6_confirmed_parking_yield_and_fresh_reengagement(self):
    for summon in (False, True):
      d = Drive()
      if summon:
        d.di(2, 9)
      else:
        d.status(request=1)
        d.di(2)
      for name in ('DAS_steeringControl', 'APS_eacMonitor', 'DAS_control'):
        self.assertEqual(d.feed(name, {}, 2)[0], 0)
      self.assertFalse(d.control(True, True, True, True, True), 'confirmed manoeuvre must suppress even cancel')
      self.assertFalse(d.last_state.cruiseState.enabled)
      self.assertFalse(d.s.get_controls_allowed())
      d.status(1, 0)
      d.di(2, 1)
      for _ in range(20):
        d.advance(20)
        d.steer(0)
        self.assertFalse(d.last_state.cruiseState.enabled, 'no takeover while previous cruise remains on')
      d.di(0)
      for _ in range(15):
        d.advance(20)
        d.steer(0)
        d.di(0)
        d.status(1, 0)
      self.assertFalse(d.s.get_controls_allowed())
      d.di(2)
      self.assertTrue(d.last_state.cruiseState.enabled)
      self.assertTrue(d.s.get_controls_allowed())

  def test_AP7_AP8_no_late_enable_from_stale_cancel_brake_or_timeout(self):
    for veto in ('stale', 'bad', 'cancel', 'brake', 'timeout'):
      d = Drive()
      if veto == 'stale':
        d.status(3)
      d.advance(10)
      d.steer(1)
      d.advance(50)
      d.di(2)
      if veto == 'brake':
        d.brake = 1
        d.feed('ESP_status', {'ESP_driverBrakeApply': 2})
        d.brake = 0
        d.feed('ESP_status', {'ESP_driverBrakeApply': 1})
      elif veto == 'cancel':
        d.di(0)
      elif veto == 'timeout':
        d.advance(1001)
      if veto != 'stale':
        d.status(3, bad=(veto == 'bad'))
      d.advance(10)
      d.steer()
      self.assertFalse(d.last_state.cruiseState.enabled, veto)
      self.assertFalse(d.s.get_controls_allowed(), veto)

  def test_AP9_cancel_AEB_and_G8_candidate(self):
    d = Drive()
    frames = d.control(cancel=True)
    self.assertEqual([f[0] for f in frames], [0x2B9], 'driver cancel must remain available outside parking yield')
    d.di(2)
    d.control(True, True, True, True)
    d.cc_sp.longOwner = 'stock'
    d.cc_sp.longOwnerRequest = 1
    d.advance(10)
    self.assertIn(0x2B9, [f[0] for f in d.control(True, True, True, False)], 'G8 candidate must survive')
    self.assertEqual(d.long(DAS_aebEvent=1)[0], 0)
    for f in d.control(True, True, True, True):
      if f[0] == 0x2B9:
        self.assertFalse(d.s.safety_tx_hook(lib.make_CANPacket(f[0], f[2], f[1])))

  def test_AP10_permission_fault_is_not_host_disengagement(self):
    for mads in (False, True):
      d = Drive()
      if mads:
        d.s.set_mads_params(True, False, False)
        d.s.set_heartbeat_engaged_mads(True)
      else:
        d.s.heartbeat_engaged = True
      # A safety/RX fault can remove permission before selfdrived disengages.
      # It must not instantly forward ordinary OEM AP execution frames.
      d.s.set_controls_allowed(False)
      d.s.set_controls_allowed_lateral(False)
      for addr in OWNED:
        self.assertEqual(d.s.safety_fwd_hook(2, addr), -1, 'permission loss is not standby')
      self.assertEqual(d.long()[0], -1)
      d.s.heartbeat_engaged = False
      d.s.set_heartbeat_engaged_mads(False)
      for addr in OWNED:
        self.assertEqual(d.s.safety_fwd_hook(2, addr), 0)

  def test_AP11_MADS_neutral_long_readiness_without_fabricated_cruise_enable(self):
    for legacy in (False, True):
      for stale_accel in (-2., 1.5):
        d = Drive(legacy=legacy)
        d.s.set_mads_params(True, False, False)
        d.s.set_controls_allowed_lateral(True)
        d.s.set_heartbeat_engaged_mads(True)
        d.cc.actuators.accel = stale_accel
        ready = []
        for i in range(100):
          d.advance(10)
          if i % 4 == 0:
            self.assertEqual(d.long()[0], -1, 'SP owner blocks OEM longitudinal while MADS is engaged')
          # This sparse fixture does not model CAN liveness; these readiness
          # prerequisites are the fresh/drive values observed at 17:04.
          d.ci.CS.out.gearShifter = 'drive'
          d.ci.CS.out.canValid = True
          d.ci.CS.out.canTimeout = False
          for addr, data, bus in d.control(mads=True, lat=True):
            if addr != 0x2B9:
              continue
            ready.append((d.now, data))
            self.assertEqual(((data[5] & 15) << 5) | (data[4] >> 3), 375)
            self.assertEqual(((data[6] & 31) << 4) | (data[5] >> 4), 375)
            self.assertEqual(data[1] >> 4, 4)
            self.assertEqual(data[2] & 3, 0)
            self.assertTrue(d.s.safety_tx_hook(lib.make_CANPacket(addr, bus, data)))
            self.assertEqual(d.last_applied.accel, 0.)
          self.assertFalse(d.last_state.cruiseState.enabled)
          self.assertFalse(d.s.get_controls_allowed())
        self.assertEqual(len(ready), 25, 'MADS-only must retain neutral longitudinal readiness')

  def test_AP12_readiness_vetoes_and_ownership(self):
    for veto in ('brake', 'reverse', 'park', 'can_invalid', 'can_timeout', 'aeb', 'maneuver', 'stock_owner', 'not_capable'):
      d = Drive()
      d.ci.CS.out.gearShifter = 'drive'
      d.ci.CS.out.canValid = True
      if veto == 'brake':
        d.ci.CS.out.brakePressed = True
      elif veto in ('reverse', 'park'):
        d.ci.CS.out.gearShifter = veto
      elif veto == 'can_invalid':
        d.ci.CS.out.canValid = False
      elif veto == 'can_timeout':
        d.ci.CS.out.canTimeout = True
      elif veto == 'aeb':
        d.ci.CS.out.stockAeb = True
      elif veto == 'maneuver':
        d.status(request=1)
      elif veto == 'stock_owner':
        d.cc_sp.longOwner = 'stock'
      else:
        d.cp.openpilotLongitudinalControl = False
      self.assertNotIn(0x2B9, [f[0] for f in d.control(mads=True, lat=True)], veto)


if __name__ == '__main__':
  unittest.main()
