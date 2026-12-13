"""Threaded producer-consumer simulation using real counting semaphores."""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any


class ProducerConsumerSimulation:
    """A bounded FIFO guarded by empty/full/mutex semaphores."""

    def __init__(self, producers: int = 2, capacity: int = 5, consumers: int = 2,
                 producer_speed: float = 1.8, consumer_speed: float = 2.6):
        self._lock = threading.RLock()
        self._threads: list[threading.Thread] = []
        self._sequence = 0
        self._events: deque[dict[str, Any]] = deque(maxlen=32)
        self._configure_values(producers, capacity, consumers, producer_speed, consumer_speed)
        self._initialize_runtime()

    def _configure_values(self, producers: int, capacity: int, consumers: int,
                          producer_speed: float, consumer_speed: float) -> None:
        self.producer_count = self._bounded_int(producers, 1, 8, "producers")
        self.capacity = self._bounded_int(capacity, 1, 12, "capacity")
        self.consumer_count = self._bounded_int(consumers, 1, 8, "consumers")
        self.producer_speed = self._bounded_float(producer_speed, 0.3, 8.0, "producer_speed")
        self.consumer_speed = self._bounded_float(consumer_speed, 0.3, 8.0, "consumer_speed")

    @staticmethod
    def _bounded_int(value: Any, low: int, high: int, name: str) -> int:
        try:
            result = int(value)
        except (TypeError, ValueError):
            raise ValueError(f"{name} must be a whole number") from None
        if not low <= result <= high:
            raise ValueError(f"{name} must be between {low} and {high}")
        return result

    @staticmethod
    def _bounded_float(value: Any, low: float, high: float, name: str) -> float:
        try:
            result = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{name} must be a number") from None
        if not low <= result <= high:
            raise ValueError(f"{name} must be between {low:g} and {high:g} seconds")
        return result

    def _initialize_runtime(self, items: list[dict[str, Any]] | None = None) -> None:
        self.buffer: deque[dict[str, Any]] = deque(items or [])
        if len(self.buffer) > self.capacity:
            raise ValueError("Capacity cannot be less than the current buffer occupancy")
        self.empty = threading.Semaphore(self.capacity - len(self.buffer))
        self.full = threading.Semaphore(len(self.buffer))
        self.mutex = threading.Semaphore(1)
        self._stop_event = threading.Event()
        self._run_event = threading.Event()
        self._step_gate = threading.Semaphore(0)
        self._step_mode = False
        self._step_target: str | None = None
        self._step_turn = 0
        self._active = False
        self._states = {
            **{f"P{i}": {"id": f"P{i}", "kind": "producer", "state": "Ready", "item": None}
               for i in range(1, self.producer_count + 1)},
            **{f"C{i}": {"id": f"C{i}", "kind": "consumer", "state": "Ready", "item": None}
               for i in range(1, self.consumer_count + 1)},
        }
        self.produced = getattr(self, "produced", 0)
        self.consumed = getattr(self, "consumed", 0)
        self._record("Simulation is ready")

    def _record(self, message: str) -> None:
        self._events.append({"message": message, "time": time.strftime("%H:%M:%S")})

    def _set_state(self, process_id: str, state: str, item: Any = None) -> None:
        with self._lock:
            if process_id in self._states:
                self._states[process_id]["state"] = state
                self._states[process_id]["item"] = item

    def _await_run(self, process_id: str) -> bool:
        while not self._stop_event.is_set():
            if self._run_event.wait(0.15):
                return not self._stop_event.is_set()
            self._set_state(process_id, "Paused" if not self._active else "Waiting")
        return False

    def _await_resource(self, semaphore: threading.Semaphore, process_id: str,
                        unavailable_state: str) -> bool:
        """Wait cancellably; paused step attempts return their permit for later."""
        while not self._stop_event.is_set():
            if not self._run_event.is_set():
                if self._step_mode:
                    self._step_gate.release()
                return False
            if semaphore.acquire(timeout=0.15):
                if self._stop_event.is_set() or not self._run_event.is_set():
                    semaphore.release()
                    if self._step_mode:
                        self._step_gate.release()
                    return False
                return True
            self._set_state(process_id, unavailable_state)
        return False

    def _get_step_permission(self, process_id: str) -> bool:
        if not self._step_mode:
            return True
        while not self._stop_event.is_set() and self._run_event.is_set():
            with self._lock:
                target = self._step_target
            if process_id != target:
                self._stop_event.wait(0.05)
                continue
            if self._step_gate.acquire(timeout=0.15):
                if not self._run_event.is_set():
                    self._step_gate.release()
                    return False
                return True
        return False

    def _finish_step(self) -> None:
        with self._lock:
            stepped = self._step_mode
            if stepped:
                self._run_event.clear()
                for process in self._states.values():
                    if process["state"] == "Running":
                        process["state"] = "Paused"

    def _producer(self, process_id: str) -> None:
        while self._await_run(process_id):
            if not self._get_step_permission(process_id):
                continue
            if not self._await_resource(self.empty, process_id, "Waiting"):
                continue
            acquired_mutex = False
            try:
                while not self._stop_event.is_set() and self._run_event.is_set():
                    if self.mutex.acquire(timeout=0.15):
                        acquired_mutex = True
                        break
                if not acquired_mutex:
                    self.empty.release()
                    if self._step_mode:
                        self._step_gate.release()
                    continue
                with self._lock:
                    if self._stop_event.is_set() or not self._run_event.is_set():
                        self.empty.release()
                        continue
                    self._sequence += 1
                    item = {"value": f"{self._sequence:02d}", "sequence": self._sequence}
                    self.buffer.append(item)
                    self.produced += 1
                    self._states[process_id].update(state="Running", item=item["value"])
                    self._record(f"{process_id} produced item {item['value']}")
                self.full.release()
                self._finish_step()
                if not self._step_mode:
                    self._stop_event.wait(self.producer_speed)
            finally:
                if acquired_mutex:
                    self.mutex.release()

    def _consumer(self, process_id: str) -> None:
        while self._await_run(process_id):
            if not self._get_step_permission(process_id):
                continue
            if not self._await_resource(self.full, process_id, "Waiting"):
                continue
            acquired_mutex = False
            try:
                while not self._stop_event.is_set() and self._run_event.is_set():
                    if self.mutex.acquire(timeout=0.15):
                        acquired_mutex = True
                        break
                if not acquired_mutex:
                    self.full.release()
                    if self._step_mode:
                        self._step_gate.release()
                    continue
                with self._lock:
                    if self._stop_event.is_set() or not self._run_event.is_set():
                        self.full.release()
                        continue
                    item = self.buffer.popleft()
                    self.consumed += 1
                    self._states[process_id].update(state="Running", item=item["value"])
                    self._record(f"{process_id} consumed item {item['value']}")
                self.empty.release()
                self._finish_step()
                if not self._step_mode:
                    self._stop_event.wait(self.consumer_speed)
            finally:
                if acquired_mutex:
                    self.mutex.release()

    def _launch_workers(self) -> None:
        self._threads = []
        for i in range(1, self.producer_count + 1):
            thread = threading.Thread(target=self._producer, args=(f"P{i}",), daemon=True)
            self._threads.append(thread)
        for i in range(1, self.consumer_count + 1):
            thread = threading.Thread(target=self._consumer, args=(f"C{i}",), daemon=True)
            self._threads.append(thread)
        for thread in self._threads:
            thread.start()

    def start(self) -> None:
        with self._lock:
            if self._active and self._run_event.is_set():
                return
            self._active = True
            self._step_mode = False
            self._step_target = None
            while self._step_gate.acquire(blocking=False):
                pass
            self._record("Simulation started")
            if not any(t.is_alive() for t in self._threads):
                self._launch_workers()
            self._run_event.set()

    def pause(self) -> None:
        with self._lock:
            self._run_event.clear()
            self._active = True
            for item in self._states.values():
                if item["state"] not in ("Blocked",):
                    item["state"] = "Paused"
            self._record("Simulation paused")

    def stop(self) -> None:
        self._stop_workers(preserve=True)
        with self._lock:
            self._active = False
            for item in self._states.values():
                item["state"] = "Ready"
                item["item"] = None
            self._record("Simulation stopped")

    def _stop_workers(self, preserve: bool) -> None:
        current_items = list(self.buffer) if preserve and hasattr(self, "buffer") else []
        self._stop_event.set()
        self._run_event.set()
        for _ in self._threads:
            self._step_gate.release()
        for thread in self._threads:
            if thread.is_alive():
                thread.join(timeout=0.8)
        self._threads = []
        self._initialize_runtime(current_items)

    def step_forward(self) -> None:
        with self._lock:
            self._active = True
            self._step_mode = True
            if len(self.buffer) == 0:
                kind = "P"
            elif len(self.buffer) == self.capacity:
                kind = "C"
            else:
                kind = "P" if self._step_turn % 2 == 0 else "C"
            self._step_turn += 1
            index = ((self._step_turn - 1) // 2) % (self.producer_count if kind == "P" else self.consumer_count) + 1
            self._step_target = f"{kind}{index}"
            if not any(t.is_alive() for t in self._threads):
                self._launch_workers()
            self._run_event.clear()
            self._run_event.set()
            self._step_gate.release()
            self._record("Step advanced")

    def reset(self) -> None:
        self._stop_workers(preserve=False)
        with self._lock:
            self._active = False
            self.produced = 0
            self.consumed = 0
            self._sequence = 0
            self.buffer.clear()
            self._initialize_runtime([])
            self._record("Simulation reset")

    def configure(self, values: dict[str, Any]) -> None:
        allowed = {"producers", "capacity", "consumers", "producer_speed", "consumer_speed"}
        unknown = set(values) - allowed
        if unknown:
            raise ValueError("Unsupported configuration option")
        with self._lock:
            current = {
                "producers": self.producer_count, "capacity": self.capacity,
                "consumers": self.consumer_count, "producer_speed": self.producer_speed,
                "consumer_speed": self.consumer_speed,
            }
            current.update(values)
            new_capacity = self._bounded_int(current["capacity"], 1, 12, "capacity")
            if new_capacity < len(self.buffer):
                raise ValueError("Empty some buffer slots before reducing capacity")
        self._stop_workers(preserve=True)
        with self._lock:
            self._configure_values(**current)
            self._initialize_runtime(list(self.buffer))
            self._active = False
            self._record("Configuration updated")

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            running = self._run_event.is_set()
            processes = [dict(p) for p in self._states.values()]
            return {
                "processes": processes,
                "producers": [p for p in processes if p["kind"] == "producer"],
                "consumers": [p for p in processes if p["kind"] == "consumer"],
                "buffer": list(self.buffer), "capacity": self.capacity,
                "occupancy": len(self.buffer), "produced": self.produced,
                "consumed": self.consumed,
                "status": "running" if running else ("paused" if self._active else "stopped"),
                "config": {"producers": self.producer_count, "capacity": self.capacity,
                           "consumers": self.consumer_count, "producer_speed": self.producer_speed,
                           "consumer_speed": self.consumer_speed},
                "events": list(self._events),
                "semaphores": {"empty": self.capacity - len(self.buffer), "full": len(self.buffer), "mutex": 1},
            }
