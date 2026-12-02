// can_task.h
// High-priority FreeRTOS task: owns the DTC bank, the
// sensor table and the simulation profile. It receives CAN frames from the
// MCP2515 and answers them through the protocol core, applies Commands from
// the UI task and republishes a Snapshot every tick.
#pragma once

// Create the queues, initialise the CAN controller, load the start-up
// scenario (last used, else factory) and start the task. Call once from
// setup(), after hal::spi_bus_init() and storage::init().
void can_task_start();

#if defined(LATENCY_PROBE)
#include <Print.h>
// Response-latency probe, custom-board-latency build only. See the comment
// above s_rx_us in can_task.cpp for what is measured.
void can_latency_dump(Print& out);     // freezes capture while it prints
void can_latency_status(Print& out);   // one line with the counters
void can_latency_reset();
#endif
