# ESP32-C6: load this driver instead of the original, never both.
# Keep the original bus routing, 500 kbit/s listen-only mode and MQTT fields.
# Set show_cells to false for a compact summary web view.
class twai_cls
  var unsigned_cells, remaining_wh, total_wh
  var cells, probes, volts, show_cells
  var twai_speed, twai_mode                                    # (int, int)
  var active                                                   # (bool)
  var batt_voltage, batt_current, batt_temp                    # (float, float, float)
  var batt_soc, batt_soh                                       # (int, int)
  var batt_charge_cutoff_volt, batt_discharge_cutoff_volt      # (float, float)
  var batt_max_charge_current, batt_max_discharge_current      # (float, float)
  var max_cell_voltage_batt, min_cell_voltage_batt             # (float, float)   max_cell_voltage min_cell_voltage
  var max_cell_voltage_batt_num, min_cell_voltage_batt_num     # (int, int)       max_cell_voltage_num min_cell_voltage_num
  var max_temp_batt, min_temp_batt                             # (float, float)   max_cell_temp, min_cell_temp
  var max_temp_batt_num, min_temp_batt_num                     # (int, int)       max_cell_temp_num, min_cell_temp_num
  var batt_status, cycle_count                                 # (string, int)
  var max_cell_voltage_module, min_cell_voltage_module         # (float, float)   max_module_voltage, min_module_voltage
  var max_cell_voltage_module_num, min_cell_voltage_module_num # (int, int)       max_module_voltage_num, min_module_voltage_num
  var max_temp_module, min_temp_module                         # (float, float)   max_module_temp, min_module_temp
  var max_temp_module_num, min_temp_module_num                 # (int, int)       max_module_temp_num, min_module_temp_num
  var batt_charge_forbidden, batt_discharge_forbidden          # (bool, bool)
  var battery1_voltage, battery2_voltage, battery3_voltage     # (float, float, float)
  var battery1_current, battery2_current, battery3_current     # (float, float, float)
  var battery1_max_cell_voltage, battery1_min_cell_voltage     # (float, float)
  var battery2_max_cell_voltage, battery2_min_cell_voltage     # (float, float)
  var battery3_max_cell_voltage, battery3_min_cell_voltage     # (float, float)
  var battery1_cell_voltages, battery2_cell_voltages, battery3_cell_voltages
  var battery1_modules_temps, battery2_modules_temps, battery3_modules_temps


  def init()
    # Set TWAI RX/TX pins in module configuration
    self.twai_speed = 5        # 0 = 25K, 1 = 50K, 2 = 100K, 3 = 125K, 4 = 250K, 5 = 500K, 6 = 800K, 7 = 1Mbits
    self.twai_mode = 2         # 0 = TWAI_MODE_NORMAL, 1 = TWAI_MODE_NO_ACK, 2 = TWAI_MODE_LISTEN_ONLY
    self.active = 0
    self.batt_voltage = 0
    self.batt_current = 0
    self.batt_temp = 0
    self.batt_soc = 0
    self.batt_soh = 0
    self.batt_charge_cutoff_volt = 0
    self.batt_discharge_cutoff_volt = 0
    self.batt_max_charge_current = 0
    self.batt_max_discharge_current = 0
    self.max_cell_voltage_batt = 0
    self.min_cell_voltage_batt = 0
    self.max_cell_voltage_batt_num = 0
    self.min_cell_voltage_batt_num = 0
    self.max_temp_batt = 0
    self.min_temp_batt = 0
    self.max_temp_batt_num = 0
    self.min_temp_batt_num = 0
    self.batt_status = ""
    self.cycle_count = 0
    self.max_cell_voltage_module = 0
    self.min_cell_voltage_module = 0
    self.max_cell_voltage_module_num = 0
    self.min_cell_voltage_module_num = 0
    self.max_temp_module = 0
    self.min_temp_module = 0
    self.max_temp_module_num = 0
    self.min_temp_module_num = 0
    self.batt_charge_forbidden = 0
    self.batt_discharge_forbidden = 0
    self.battery1_voltage = 0
    self.battery2_voltage = 0
    self.battery3_voltage = 0
    self.battery1_current = 0
    self.battery2_current = 0
    self.battery3_current = 0
    self.battery1_max_cell_voltage = 0
    self.battery1_min_cell_voltage = 0
    self.battery2_max_cell_voltage = 0
    self.battery2_min_cell_voltage = 0
    self.battery3_max_cell_voltage = 0
    self.battery3_min_cell_voltage = 0
    self.battery1_cell_voltages = []
    self.battery2_cell_voltages = []
    self.battery3_cell_voltages = []
    self.battery1_modules_temps = []
    self.battery2_modules_temps = []
    self.battery3_modules_temps = []
    self.battery1_cell_voltages.resize(180)
    self.battery2_cell_voltages.resize(180)
    self.battery3_cell_voltages.resize(180)
    self.battery1_modules_temps.resize(12)
    self.battery2_modules_temps.resize(12)
    self.battery3_modules_temps.resize(12)

    self.cells = [self.battery1_cell_voltages, self.battery2_cell_voltages, self.battery3_cell_voltages]
    self.probes = [self.battery1_modules_temps, self.battery2_modules_temps, self.battery3_modules_temps]
    self.show_cells = true
    # Cache raw bytes so a new 0x4230 minimum also updates prior readings.
    # Resized cell lists start at nil. Byte zero is a valid 3.200 V sample.
    self.unsigned_cells = false
    self.volts = []
    self.volts.resize(256)
    for code:0..255
      var raw = code
      if raw >= 128 raw -= 256 end
      self.volts[code] = raw * 0.0025 + 3.2
    end
    for i:1..12
        self.battery1_modules_temps[ i - 1 ] = 0
        self.battery2_modules_temps[ i - 1 ] = 0
        self.battery3_modules_temps[ i - 1 ] = 0
    end

  end

  #----------------------------------------------------------------------------------------------
  Allow TWAI driver configuration on restart (if this file is installed by preinit.be)
  ----------------------------------------------------------------------------------------------#
  def config(bus)
    # Tasmota xdrv_91: bits 5..10 encode RX queue depth minus one.
    # Load via preinit.be and reboot to apply. Older builds may ignore these bits.
    var rx_depth = 64
    return ((rx_depth - 1) << 5) | (self.twai_mode << 3) | self.twai_speed
  end

  #----------------------------------------------------------------------------------------------
  Decode Dyness(Pylon) Battery CAN-bus messages and sends it to ....
  ----------------------------------------------------------------------------------------------#
  def decode(param, ident, data1, data2)
    var bus = param & 15
    var id = ident & 0x1fffffff
    # Dispatch the high-volume frames first. No per-frame containers or strings.
    if bus == 1 && id >= 0x18FF9701 && id <= 0x18FF9803
      var idx = (id & 255) - 1
      if idx < 0 || idx > 2 return end
      var seq = data1 & 255
      if ((param >> 4) & 15) != 8 || ((data2 >> 24) & 255) != 255 - seq
        return
      end
      var n = seq - 1
      if id <= 0x18FF9703
        if n < 0 || n > 177 || n % 3 != 0
          return
        end
        var c = self.cells[idx]
        c[n] = (data1 >> 8) & 255
        c[n+1] = (data1 >> 24) & 255
        c[n+2] = (data2 >> 8) & 255
      else
        if seq != 1 && seq != 7
          return
        end
        var t = self.probes[idx]
        t[n] = ((data1 >> 8) & 255) - 40
        t[n+1] = ((data1 >> 16) & 255) - 40
        t[n+2] = ((data1 >> 24) & 255) - 40
        t[n+3] = (data2 & 255) - 40
        t[n+4] = ((data2 >> 8) & 255) - 40
        t[n+5] = ((data2 >> 16) & 255) - 40
      end
      self.active = 1
      return
    end
    if id == 0x18FF9A6E
      if ((param >> 4) & 15) == 8 && (data1 & 255) == 3
        self.remaining_wh = (((data1 >> 24) & 255) | ((data2 & 255) << 8)) * 10
        self.total_wh = ((data2 >> 8) & 65535) * 10
        self.active = 1
      end
      return
    end
    if id > 0x4280 && (bus != 2 || id < 0x18FFF201 || id > 0x18FFF303) return end
    if id == 0x4210                                   # Status
        self.batt_voltage = (data1 & 0xffff) * 0.1
        self.batt_current = (data1 >> 16) * 0.1 - 3000
        self.batt_temp = (data2 & 0xffff)* 0.1 - 100
        self.batt_soc = (data2 >> 16 & 0xff)
        self.batt_soh = (data2 >> 24)
    elif id == 0x4220
        self.batt_charge_cutoff_volt = (data1 & 0xffff) * 0.1
        self.batt_discharge_cutoff_volt = (data1 >> 16) * 0.1
        self.batt_max_charge_current = (data2 & 0xffff) * 0.1 - 3000
        self.batt_max_discharge_current = (data2 >> 16) * 0.1 - 3000
    elif id == 0x4230 && bus == 1 && ((param >> 4) & 15) == 8
        var minimum = (data1 >> 16) & 65535
        var unsigned_mode = minimum > 3200 && minimum != 65535
        if self.unsigned_cells != unsigned_mode
          self.unsigned_cells = unsigned_mode
          var offset = 256
          if unsigned_mode offset = 0 end
          for code:128..255
            self.volts[code] = (code - offset) * 0.0025 + 3.2
          end
        end
        self.max_cell_voltage_batt = (data1 & 0xffff) * 0.001
        self.min_cell_voltage_batt = minimum * 0.001
        self.max_cell_voltage_batt_num = (data2 & 0xffff)
        self.min_cell_voltage_batt_num = (data2 >> 16)
    elif id == 0x4240
        self.max_temp_batt = (data1 & 0xffff) * 0.1 - 100
        self.min_temp_batt = (data1 >> 16) * 0.1 - 100
        self.max_temp_batt_num = (data2 & 0xffff)
        self.min_temp_batt_num = (data2 >> 16)
    elif id == 0x4250
        if data1 & 0xff == 0
            self.batt_status = "Sleep"
        elif data1 & 0xff == 1
            self.batt_status = "Charge"
        elif data1 & 0xff == 2
            self.batt_status = "Discharge"
        elif data1 & 0xff == 3
            self.batt_status = "Idle"
        else
            self.batt_status = "Unknown"
        end
        self.cycle_count = (data1 >> 8 & 0xffff)
    elif id == 0x4260
        self.max_cell_voltage_module = (data1 & 0xffff) * 0.001
        self.min_cell_voltage_module = (data1 >> 16) * 0.001
        self.max_cell_voltage_module_num = (data2 & 0xffff)
        self.min_cell_voltage_module_num = (data2 >> 16)
    elif id == 0x4270
        self.max_temp_module = (data1 & 0xffff) * 0.1 - 100
        self.min_temp_module = (data1 >> 16) * 0.1 - 100
        self.max_temp_module_num = (data2 & 0xffff)
        self.min_temp_module_num = (data2 >> 16)
    elif id == 0x4280
        if data1 & 0xff == 0xaa
            self.batt_charge_forbidden = 1
        else
            self.batt_charge_forbidden = 0
        end
        if data1 >> 8 & 0xff == 0xaa
            self.batt_discharge_forbidden = 1
        else
            self.batt_discharge_forbidden = 0
        end
    elif id == 0x18FFF201 && bus == 2
        self.battery1_voltage = (data1 & 0xffff) * 0.1
        self.battery1_max_cell_voltage = (data1 >> 16) * 0.001
        self.battery1_min_cell_voltage = (data2 & 0xffff) * 0.001
    elif id == 0x18FFF202 && bus == 2
        self.battery2_voltage = (data1 & 0xffff) * 0.1
        self.battery2_max_cell_voltage = (data1 >> 16) * 0.001
        self.battery2_min_cell_voltage = (data2 & 0xffff) * 0.001
    elif id == 0x18FFF203 && bus == 2
        self.battery3_voltage = (data1 & 0xffff) * 0.1
        self.battery3_max_cell_voltage = (data1 >> 16) * 0.001
        self.battery3_min_cell_voltage = (data2 & 0xffff) * 0.001
    elif id == 0x18FFF301 && bus == 2
        self.battery1_current = (data1 >> 16) * -0.1 + 3200
    elif id == 0x18FFF302 && bus == 2
        self.battery2_current = (data1 >> 16) * -0.1 + 3200
    elif id == 0x18FFF303 && bus == 2
        self.battery3_current = (data1 >> 16) * -0.1 + 3200
    else
      return
    end
    self.active = 1
  end

  #----------------------------------------------------------------------------------------------
  Add sensor value to teleperiod
  ----------------------------------------------------------------------------------------------#
  def json_append()
    if !self.active return nil end                   # Exit if never decoded something
    import string
    var msg = string.format(",\"\":{\"Battery Status\":\"%s\",\"Battery SOC\":%i,\"Battery SOH\":%i,"..
                            "\"Battery Temperature\":%.1f,"..
                            "\"Battery Voltage\":%.1f,"..
                            "\"Battery Current\":%.1f,"..
                            "\"Battery Cycle count\":%i,"..
                            "\"Battery Charge Cutoff Voltage\":%.1f,"..
                            "\"Battery Discharge Cutoff Voltage\":%.1f,"..
                            "\"Battery Max Charge Current\":%.1f,"..
                            "\"Battery Max Discharge Current\":%.1f,"..
                            "\"Cell Voltage Difference\":%i,"..
                            "\"Max Cell Voltage\":%.3f,"..
                            "\"Min Cell Voltage\":%.3f,"..
                            "\"Max Cell Voltage Battery number\":%i,"..
                            "\"Min Cell Voltage Battery number\":%i,"..
                            "\"Max Cell Voltage Module number\":%i,"..
                            "\"Min Cell Voltage Module number\":%i,"..
                            "\"Max Temperature\":%.1f,"..
                            "\"Min Temperature\":%.1f,"..
                            "\"Max Temperature Battery number\":%i,"..
                            "\"Min Temperature Battery number\":%i,"..
                            "\"Max Temperature Module number\":%i,"..
                            "\"Min Temperature Module number\":%i,"..
                            "\"Battery Charge forbidden mark\":%i,"..
                            "\"Battery Discharge forbidden mark\":%i"..
                            "}",
                            self.batt_status,
                            self.batt_soc, self.batt_soh, self.batt_temp,
                            self.batt_voltage, self.batt_current,
                            self.cycle_count,
                            self.batt_charge_cutoff_volt, self.batt_discharge_cutoff_volt,
                            self.batt_max_charge_current, self.batt_max_discharge_current,
                            (self.max_cell_voltage_batt - self.min_cell_voltage_batt) * 1000,
                            self.max_cell_voltage_batt, self.min_cell_voltage_batt,
                            self.max_cell_voltage_batt_num, self.min_cell_voltage_batt_num,
                            self.max_cell_voltage_module_num, self.min_cell_voltage_module_num,
                            self.max_temp_batt, self.min_temp_batt,
                            self.max_temp_batt_num, self.min_temp_batt_num,
                            self.max_temp_module_num, self.min_temp_module_num,
                            self.batt_charge_forbidden, self.batt_discharge_forbidden)
    tasmota.response_append(msg)
  end

#  def every_second()
#        #tasmota.log(f"Voltage: {self.batt_voltage} V", 3)
#        #tasmota.log(f"Current: {self.batt_current} A", 3)
#  end

  #----------------------------------------------------------------------------------------------
    Display sensor value in the web UI
  ----------------------------------------------------------------------------------------------#
  def web_sensor()
    if !self.active return nil end                   # Exit if never decoded something
    import string
    var msg = string.format("{s}Battery Status {m}%s{e}"..
                            "{s}Battery SOC {m}%i %%{e}"..
                            "{s}Battery SOH {m}%i %%{e}"..
                            "{s}Battery Temperature {m}%.1f ᵒC{e}"..
                            "{s}Battery Voltage {m}%.1f V{e}"..
                            "{s}Battery Current {m}%.1f A{e}"..
                            "{s}Battery Cycle count {m}%i{e}"..
                            "{s}Battery Charge Cutoff Voltage {m}%.1f V{e}"..
                            "{s}Battery Discharge Cutoff Voltage {m}%.1f V{e}"..
                            "{s}Battery Max Charge Current {m}%.1f A{e}"..
                            "{s}Battery Max Discharge Current {m}%.1f A{e}"..
                            "{s}Cell Voltage Difference {m}%i mV{e}"..
                            "{s}Max Cell Voltage by Battery {m}%.3f V{e}"..
                            "{s}Min Cell Voltage by Battery {m}%.3f V{e}"..
                            "{s}Max Cell Voltage Battery number {m}%i{e}"..
                            "{s}Min Cell Voltage Battery number {m}%i{e}"..
                            "{s}Max Cell Voltage Module number {m}%i{e}"..
                            "{s}Min Cell Voltage Module number {m}%i{e}"..
                            #"{s}Max Cell Voltage by Module {m}%.3f V{e}"..
                            #"{s}Min Cell Voltage by Module {m}%.3f V{e}"..
                            "{s}Max Temperature by Battery {m}%.1f ᵒC{e}"..
                            "{s}Min Temperature by Battery {m}%.1f ᵒC{e}"..
                            "{s}Max Temperature Battery number {m}%i{e}"..
                            "{s}Min Temperature Battery number {m}%i{e}"..
                            "{s}Max Temperature Module number {m}%i{e}"..
                            "{s}Min Temperature Module number {m}%i{e}"..
                            #"{s}Max Temperature by Module {m}%.1f ᵒC{e}"..
                            #"{s}Min Temperature by Module {m}%.1f ᵒC{e}"..
                            "{s}Battery Charge forbidden mark {m}%i{e}"..
                            "{s}Battery Discharge forbidden mark {m}%i{e}"..
                            "{s}Battery1 Voltage {m}%.1f V{e}"..
                            "{s}Battery2 Voltage {m}%.1f V{e}"..
                            "{s}Battery3 Voltage {m}%.1f V{e}"..
                            "{s}Battery1 Current {m}%.1f A{e}"..
                            "{s}Battery2 Current {m}%.1f A{e}"..
                            "{s}Battery3 Current {m}%.1f A{e}"..
                            "{s}Battery1 Max Cell Voltage {m}%.3f V{e}"..
                            "{s}Battery1 Min Cell Voltage {m}%.3f V{e}"..
                            "{s}Battery2 Max Cell Voltage {m}%.3f V{e}"..
                            "{s}Battery2 Min Cell Voltage {m}%.3f V{e}"..
                            "{s}Battery3 Max Cell Voltage {m}%.3f V{e}"..
                            "{s}Battery3 Min Cell Voltage {m}%.3f V{e}"..
                            "",
                            self.batt_status,
                            self.batt_soc, self.batt_soh, self.batt_temp,
                            self.batt_voltage, self.batt_current,
                            self.cycle_count,
                            self.batt_charge_cutoff_volt, self.batt_discharge_cutoff_volt,
                            self.batt_max_charge_current, self.batt_max_discharge_current,
                            (self.max_cell_voltage_batt - self.min_cell_voltage_batt) * 1000,
                            self.max_cell_voltage_batt, self.min_cell_voltage_batt,
                            self.max_cell_voltage_batt_num, self.min_cell_voltage_batt_num,
                            self.max_cell_voltage_module_num, self.min_cell_voltage_module_num,
                            #self.max_cell_voltage_module, self.min_cell_voltage_module,
                            self.max_temp_batt, self.min_temp_batt,
                            self.max_temp_batt_num, self.min_temp_batt_num,
                            self.max_temp_module_num, self.min_temp_module_num,
                            #self.max_temp_module, self.min_temp_module,
                            self.batt_charge_forbidden, self.batt_discharge_forbidden,
                            self.battery1_voltage,
                            self.battery2_voltage,
                            self.battery3_voltage,
                            self.battery1_current,
                            self.battery2_current,
                            self.battery3_current,
                            self.battery1_max_cell_voltage,
                            self.battery1_min_cell_voltage,
                            self.battery2_max_cell_voltage,
                            self.battery2_min_cell_voltage,
                            self.battery3_max_cell_voltage,
                            self.battery3_min_cell_voltage)
    if self.total_wh != nil
      msg += string.format("{s}Remaining / total energy{m}%i / %i Wh{e}", self.remaining_wh, self.total_wh)
    end
    # End the BMS block so Battery 1 gets the same separator as the others.
    tasmota.web_send_decimal(msg)
    # Share formatted values across all 18 modules for this refresh only.
    var labels = {0: "-- V "}
    var line = []
    line.resize(10)
    for b:0..2
      # Add a second rule below Tasmota's standard module separator.
      msg = "<tr><td colspan='2' style='padding:0;height:2px;border-bottom:1px solid currentColor'></td></tr>"
      var sum = self.battery_sum(self.cells[b])
      if sum == nil
        msg += string.format("{s}Battery %i cell sum{m}-- V{e}", b+1)
      else
        msg += string.format("{s}Battery %i cell sum{m}%.3f V{e}", b+1, sum)
      end
      var t = self.probes[b]
      for m:0..5
        var k = m * 2
        msg += string.format("{s}B%i module %i", b+1, m+1)
        var temps = string.format("{m}%i / %i °C{e}", t[k], t[k+1])
        if self.show_cells
          msg += self.format_module(self.cells[b], m * 30, labels, line, temps)
        else
          msg += temps
        end
        # Tasmota inserts a separator between web_send_decimal calls.
        tasmota.web_send_decimal(msg)
        msg = ""
      end
    end
  end

  # Sum in 2.5 mV steps to avoid rounding each cell before adding.
  def battery_sum(c)
    var steps = 180 * 1280
    var signed_mode = !self.unsigned_cells
    for i:0..179
      var raw = c[i]
      if raw == nil return nil end
      if signed_mode && raw >= 128 raw -= 256 end
      steps += raw
    end
    return steps * 0.0025
  end

  def format_module(c, start, labels, line, temps)
    import string
    var rows = ""
    var total = 0.0
    var count = 0
    var low = self.min_cell_voltage_batt
    var span = self.max_cell_voltage_batt - low
    for row:0..2
      var n = start + row * 10
      for j:0..9
        var raw = c[n+j]
        var value = 0.0
        if raw != nil
          value = self.volts[raw]
          total += value
          count += 1
        end
        var key = int(value * 1000 + 0.5)
        var label = labels.find(key)
        if label == nil
          var green = 128
          if span > 0
            green = int((value - low) * 255 / span)
            if green < 0 green = 0 end
            if green > 255 green = 255 end
          end
          label = string.format("<font color='#00%02X%02X'>%.3f V </font>", green, 255-green, value)
          labels[key] = label
        end
        line[j] = label
      end
      rows += string.format(
        "{s}%s%s%s%s%s%s%s%s%s%s{e}",
        line[0], line[1], line[2], line[3], line[4], line[5], line[6], line[7], line[8], line[9])
    end
    if count == 30
      return string.format(" · %.3f V", total) + temps + rows
    else
      return " · -- V" + temps + rows
    end
  end
end

twai = twai_cls()
tasmota.add_driver(twai)
