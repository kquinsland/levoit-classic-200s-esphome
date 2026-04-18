#pragma once

#include <array>
#include <cstdio>
#include <cstdint>

#include "esphome/components/binary_sensor/binary_sensor.h"
#include "esphome/components/number/number.h"
#include "esphome/components/select/select.h"
#include "esphome/components/sensor/sensor.h"
#include "esphome/components/switch/switch.h"
#include "esphome/components/text_sensor/text_sensor.h"
#include "esphome/components/uart/uart.h"
#include "esphome/core/component.h"
#include "esphome/core/helpers.h"

namespace esphome::levoit_humidifier {

enum class OperatingMode : uint8_t {
  OFF = 0,
  MANUAL = 1,
  AUTO = 2,
};

class LevoitHumidifier;

class LevoitPowerSwitch : public switch_::Switch {
public:
  explicit LevoitPowerSwitch(LevoitHumidifier *parent) : parent_(parent) {}

protected:
  void write_state(bool state) override;
  LevoitHumidifier *parent_;
};

class LevoitDisplaySwitch : public switch_::Switch {
public:
  explicit LevoitDisplaySwitch(LevoitHumidifier *parent) : parent_(parent) {}

protected:
  void write_state(bool state) override;
  LevoitHumidifier *parent_;
};

class LevoitAutoStopSwitch : public switch_::Switch {
public:
  explicit LevoitAutoStopSwitch(LevoitHumidifier *parent) : parent_(parent) {}

protected:
  void write_state(bool state) override;
  LevoitHumidifier *parent_;
};

class LevoitModeSelect : public select::Select {
public:
  explicit LevoitModeSelect(LevoitHumidifier *parent) : parent_(parent) {}

protected:
  void control(size_t index) override;
  LevoitHumidifier *parent_;
};

class LevoitTargetHumidityNumber : public number::Number {
public:
  explicit LevoitTargetHumidityNumber(LevoitHumidifier *parent)
      : parent_(parent) {}

protected:
  void control(float value) override;
  LevoitHumidifier *parent_;
};

class LevoitManualIntensityNumber : public number::Number {
public:
  explicit LevoitManualIntensityNumber(LevoitHumidifier *parent)
      : parent_(parent) {}

protected:
  void control(float value) override;
  LevoitHumidifier *parent_;
};

class LevoitHumidifier : public PollingComponent, public uart::UARTDevice {
public:
  void setup() override;
  void dump_config() override;
  void loop() override;
  void update() override;
  float get_setup_priority() const override;

  void set_current_humidity_sensor(sensor::Sensor *sensor) {
    this->current_humidity_sensor_ = sensor;
  }
  void set_temperature_sensor(sensor::Sensor *sensor) {
    this->temperature_sensor_ = sensor;
  }
  void set_mcu_firmware_version_text_sensor(text_sensor::TextSensor *sensor) {
    this->mcu_firmware_version_text_sensor_ = sensor;
  }
  void set_water_lacking_binary_sensor(binary_sensor::BinarySensor *sensor) {
    this->water_lacking_binary_sensor_ = sensor;
  }
  void set_packet_decode_failures_sensor(sensor::Sensor *sensor) {
    this->packet_decode_failures_sensor_ = sensor;
  }
  void set_power_switch(LevoitPowerSwitch *power_switch) {
    this->power_switch_ = power_switch;
  }
  void set_display_switch(LevoitDisplaySwitch *display_switch) {
    this->display_switch_ = display_switch;
  }
  void set_auto_stop_switch(LevoitAutoStopSwitch *auto_stop_switch) {
    this->auto_stop_switch_ = auto_stop_switch;
  }
  void set_mode_select(LevoitModeSelect *mode_select) {
    this->mode_select_ = mode_select;
  }
  void set_target_humidity_number(LevoitTargetHumidityNumber *number) {
    this->target_humidity_number_ = number;
  }
  void set_manual_intensity_number(LevoitManualIntensityNumber *number) {
    this->manual_intensity_number_ = number;
  }

  void set_power_requested(bool enabled);
  void set_display_requested(bool enabled);
  void set_auto_stop_requested(bool enabled);
  void set_target_humidity_requested(uint8_t target);
  void set_manual_intensity_requested(uint8_t level);
  void set_mode_requested(OperatingMode mode);

  template <typename F> void add_on_button_event_callback(F &&callback) {
    this->button_event_callback_.add(std::forward<F>(callback));
  }

protected:
  static constexpr uint8_t SYNC_BYTE = 0xA5;
  static constexpr size_t HEADER_LENGTH = 6;
  static constexpr size_t STATUS_LENGTH = 15;
  static constexpr size_t RX_BUFFER_CAPACITY = 512;
  static constexpr size_t MAX_PAYLOAD_LENGTH = 0x5DC;
  static constexpr size_t MAX_COMMAND_BODY_LENGTH = 6;
  static constexpr size_t MAX_DECODED_BODY_LENGTH = STATUS_LENGTH;
  static constexpr size_t MAX_DECODED_APP_PAYLOAD_LENGTH =
      4 + MAX_DECODED_BODY_LENGTH;
  static constexpr size_t MAX_APP_PAYLOAD_LENGTH = 4 + MAX_COMMAND_BODY_LENGTH;
  static constexpr size_t MAX_FRAME_LENGTH =
      HEADER_LENGTH + MAX_APP_PAYLOAD_LENGTH;
  static constexpr size_t COMMAND_QUEUE_CAPACITY = 8;
  static constexpr size_t MAX_FRAMES_PER_LOOP = 4;
  static constexpr uint8_t FLAG_KIND = 0x02;
  static constexpr uint8_t FLAG_ACK = 0x10;
  static constexpr uint8_t FLAG_ACK_REQUESTED = 0x20;

  static constexpr uint16_t OPCODE_QUERY_STATUS = 0x4011;
  static constexpr uint16_t OPCODE_STATUS_UPDATE = 0x4012;
  static constexpr uint16_t OPCODE_SET_AUTO_MODE = 0x4010;
  static constexpr uint16_t OPCODE_SET_POWER = 0xA000;
  static constexpr uint16_t OPCODE_SET_DISPLAY = 0xA105;
  static constexpr uint16_t OPCODE_SET_MANUAL_LEVEL = 0xA260;
  static constexpr uint16_t OPCODE_SET_TARGET_HUMIDITY = 0xA2E8;

  struct StatusState {
    uint8_t version_patch{0};
    uint8_t version_minor{0};
    uint8_t version_major{0};
    bool enabled{false};
    bool water_lacking{false};
    bool auto_stop{false};
    bool display_enabled{false};
    uint8_t target_humidity{45};
    uint8_t current_humidity{0};
    uint8_t mode_raw{0};
    uint8_t mist_level{1};
    int8_t current_temperature{0};
  };

  struct PublishedState {
    bool valid{false};
    uint8_t version_patch{0};
    uint8_t version_minor{0};
    uint8_t version_major{0};
    uint8_t current_humidity{0};
    int8_t current_temperature{0};
    bool have_water_lacking_state{false};
    bool water_lacking{false};
    bool power_enabled{false};
    bool display_enabled{false};
    bool auto_stop{false};
    uint8_t mode_index{0};
    uint8_t target_humidity{45};
    uint8_t manual_intensity{1};
  };

  struct QueuedCommand {
    uint16_t opcode;
    bool ack_requested;
    uint8_t body_length;
    std::array<uint8_t, MAX_COMMAND_BODY_LENGTH> body{};
  };

  struct PendingCommand {
    uint8_t sequence;
    uint16_t opcode;
    bool ack_requested;
    uint8_t attempts;
    uint32_t last_send_ms;
    uint8_t payload_length;
    std::array<uint8_t, MAX_APP_PAYLOAD_LENGTH> payload{};
  };

  struct DecodedFrame {
    uint8_t flags;
    uint8_t sequence;
    size_t payload_length;
    std::array<uint8_t, MAX_DECODED_APP_PAYLOAD_LENGTH> payload{};
  };

  void read_uart_();
  void process_rx_buffer_();
  bool try_parse_frame_(DecodedFrame &frame);
  bool parse_app_payload_(const DecodedFrame &frame, uint16_t &opcode,
                          uint8_t &status, const uint8_t *&body,
                          size_t &body_length) const;
  void handle_frame_(const DecodedFrame &frame);
  void handle_status_body_(const uint8_t *body, size_t body_length);
  void publish_state_();
  void increment_decode_failures_(const char *reason);
  void maybe_send_transport_ack_(const DecodedFrame &frame, uint16_t opcode,
                                 bool app_valid);

  void queue_status_query_();
  void queue_command_(uint16_t opcode, std::initializer_list<uint8_t> body,
                      bool ack_requested = true);
  void maybe_send_next_command_();
  void transmit_pending_(bool retry);
  void check_pending_timeout_();
  bool has_pending_or_queued_query_() const;

  size_t build_app_payload_(uint16_t opcode, const uint8_t *body,
                            size_t body_length, uint8_t *payload,
                            size_t payload_capacity) const;
  size_t build_frame_(uint8_t flags, uint8_t sequence, const uint8_t *payload,
                      size_t payload_length, uint8_t *frame,
                      size_t frame_capacity) const;
  uint8_t compute_checksum_(uint8_t flags, uint8_t sequence,
                            const uint8_t *payload,
                            size_t payload_length) const;
  uint8_t compute_rx_checksum_(uint8_t flags, uint8_t sequence,
                               size_t payload_length) const;

  uint8_t rx_buffer_at_(size_t offset) const;
  void rx_buffer_pop_front_(size_t count);
  size_t command_queue_index_(size_t offset) const;

  void queue_manual_mode_commands_();
  void queue_auto_mode_commands_();
  OperatingMode current_mode_() const;
  void format_mcu_firmware_version_();
  void publish_control_states_(OperatingMode mode, bool optimistic);

  sensor::Sensor *current_humidity_sensor_{nullptr};
  sensor::Sensor *temperature_sensor_{nullptr};
  sensor::Sensor *packet_decode_failures_sensor_{nullptr};
  text_sensor::TextSensor *mcu_firmware_version_text_sensor_{nullptr};
  binary_sensor::BinarySensor *water_lacking_binary_sensor_{nullptr};

  LevoitPowerSwitch *power_switch_{nullptr};
  LevoitDisplaySwitch *display_switch_{nullptr};
  LevoitAutoStopSwitch *auto_stop_switch_{nullptr};
  LevoitModeSelect *mode_select_{nullptr};
  LevoitTargetHumidityNumber *target_humidity_number_{nullptr};
  LevoitManualIntensityNumber *manual_intensity_number_{nullptr};

  StatusState status_{};
  PublishedState published_state_{};
  bool have_status_{false};

  uint8_t next_sequence_{0};
  uint8_t desired_target_humidity_{45};
  uint8_t desired_manual_intensity_{1};
  bool desired_auto_stop_{false};
  bool target_humidity_dirty_{false};
  bool manual_intensity_dirty_{false};
  bool auto_stop_dirty_{false};
  OperatingMode last_non_off_mode_{OperatingMode::AUTO};
  bool have_water_lacking_state_{false};

  std::array<uint8_t, RX_BUFFER_CAPACITY> rx_buffer_{};
  size_t rx_buffer_head_{0};
  size_t rx_buffer_size_{0};
  std::array<QueuedCommand, COMMAND_QUEUE_CAPACITY> command_queue_{};
  size_t command_queue_head_{0};
  size_t command_queue_size_{0};
  PendingCommand pending_{};
  bool has_pending_{false};
  uint32_t decode_failures_{0};
  char mcu_firmware_version_buffer_[16]{};
  LazyCallbackManager<void(uint8_t)> button_event_callback_{};
};

} // namespace esphome::levoit_humidifier
