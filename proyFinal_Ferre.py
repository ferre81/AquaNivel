#!/usr/bin/env python3
"""Programa principal de AquaNivel."""
from __future__ import annotations

import argparse
import csv
import json
import math
import socket
import sys
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path

from aquanivel_core import (
    calcular_distancia_cm,
    calcular_nivel_pct,
    limitar,
    actualizar_estado_alarma,
    validar_calibracion,
    UMBRAL_MINIMO,
    UMBRAL_MAXIMO,
)

try:
    from PyQt6.QtCore import Qt, QThread, pyqtSignal
    from PyQt6.QtGui import QColor, QFont, QPainter, QPen, QBrush
    from PyQt6.QtWidgets import (
        QApplication, QMainWindow, QWidget, QLabel, QPushButton, QVBoxLayout,
        QHBoxLayout, QGridLayout, QFrame, QGroupBox, QDoubleSpinBox,
        QSpinBox, QSlider, QFileDialog, QMessageBox, QTextEdit, QSizePolicy,
    )
except ImportError as exc:  # Si falta PyQt6, se muestra cómo instalarlo.
    raise SystemExit(
        "No se encontró PyQt6. Instálalo con 'python3 -m pip install PyQt6' "
        "o en Raspberry Pi OS con 'sudo apt install python3-pyqt6'."
    ) from exc

# Pines BCM que se usaron en el montaje del proyecto.
PIN_ENCODER_CLK = 27
PIN_ENCODER_DT = 22
PIN_BUZZER = 10
PIN_TRIG = 23
PIN_ECHO = 24

HOST_UDP = "127.0.0.1"
PUERTO_UDP = 50052
INTERVALO_LECTURA_S = 0.35
DISTANCIA_MAX_SENSOR_M = 3.00


class ConfiguracionCompartida:
    """Guarda la calibración y el umbral que se usan durante la medición."""
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._distancia_vacio_cm = 45.0
        self._distancia_lleno_cm = 8.0
        self._umbral_pct = 80.0
        self._nivel_simulado_pct = 45.0

    def leer(self) -> dict:
        with self._lock:
            return {
                "distancia_vacio_cm": self._distancia_vacio_cm,
                "distancia_lleno_cm": self._distancia_lleno_cm,
                "umbral_pct": self._umbral_pct,
                "nivel_simulado_pct": self._nivel_simulado_pct,
            }

    def actualizar_calibracion(self, vacio_cm: float, lleno_cm: float) -> None:
        if not validar_calibracion(vacio_cm, lleno_cm):
            raise ValueError("La distancia de vacío debe superar la de lleno en más de 2 cm.")
        with self._lock:
            self._distancia_vacio_cm = float(vacio_cm)
            self._distancia_lleno_cm = float(lleno_cm)

    def ajustar_umbral(self, cambio: float) -> float:
        with self._lock:
            self._umbral_pct = limitar(
                self._umbral_pct + float(cambio), UMBRAL_MINIMO, UMBRAL_MAXIMO
            )
            return self._umbral_pct

    def fijar_umbral(self, valor: float) -> float:
        with self._lock:
            self._umbral_pct = limitar(valor, UMBRAL_MINIMO, UMBRAL_MAXIMO)
            return self._umbral_pct

    def fijar_nivel_simulado(self, valor: float) -> None:
        with self._lock:
            self._nivel_simulado_pct = limitar(valor, 0.0, 100.0)


class HiloAdquisicion(threading.Thread):
    """Toma las lecturas y las envía a la interfaz."""
    def __init__(self, modo: str, configuracion: ConfiguracionCompartida,
                 detener: threading.Event) -> None:
        super().__init__(name="adquisicion-aquanivel", daemon=True)
        self.modo = modo
        self.configuracion = configuracion
        self.detener = detener
        self._alarma_activa = False

    def _enviar(self, sock: socket.socket, datos: dict) -> None:
        mensaje = json.dumps(datos, ensure_ascii=False).encode("utf-8")
        sock.sendto(mensaje, (HOST_UDP, PUERTO_UDP))

    def run(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sensor = encoder = buzzer = None
        ultimo_paso_encoder = 0
        ultimo_cambio_buzzer = 0.0
        buzzer_encendido = False
        try:
            if self.modo == "hardware":
                try:
                    from gpiozero import DistanceSensor, RotaryEncoder, PWMOutputDevice
                except ImportError as exc:
                    raise RuntimeError(
                        "Falta gpiozero. Instala con: sudo apt install python3-gpiozero python3-lgpio"
                    ) from exc

                # Se configura el sensor y los otros dos componentes.
                sensor = DistanceSensor(
                    echo=PIN_ECHO,
                    trigger=PIN_TRIG,
                    max_distance=DISTANCIA_MAX_SENSOR_M,
                    queue_len=3,
                )
                encoder = RotaryEncoder(a=PIN_ENCODER_CLK, b=PIN_ENCODER_DT)
                buzzer = PWMOutputDevice(PIN_BUZZER, frequency=880, initial_value=0)

            while not self.detener.is_set():
                cfg = self.configuracion.leer()
                if self.modo == "sim":
                    nivel_pct = cfg["nivel_simulado_pct"]
                    distancia_cm = calcular_distancia_cm(
                        nivel_pct, cfg["distancia_vacio_cm"], cfg["distancia_lleno_cm"]
                    )
                else:
                    # gpiozero entrega la distancia en metros, por eso se pasa a centímetros.
                    distancia_cm = float(sensor.distance) * 100.0

                    # Cada paso del encoder cambia el umbral en 5 puntos porcentuales.
                    pasos = int(encoder.steps)
                    diferencia = pasos - ultimo_paso_encoder
                    if diferencia:
                        self.configuracion.ajustar_umbral(5.0 * diferencia)
                        ultimo_paso_encoder = pasos
                        cfg = self.configuracion.leer()

                    nivel_pct = calcular_nivel_pct(
                        distancia_cm,
                        cfg["distancia_vacio_cm"],
                        cfg["distancia_lleno_cm"],
                    )

                alarma = actualizar_estado_alarma(
                    nivel_pct, cfg["umbral_pct"], self._alarma_activa
                )
                self._alarma_activa = alarma

                # El buzzer suena por intervalos mientras la alarma está activa.
                if buzzer is not None:
                    ahora = time.monotonic()
                    if alarma:
                        if ahora - ultimo_cambio_buzzer >= 0.35:
                            buzzer_encendido = not buzzer_encendido
                            buzzer.value = 0.65 if buzzer_encendido else 0.0
                            ultimo_cambio_buzzer = ahora
                    else:
                        buzzer.off()
                        buzzer_encendido = False

                datos = {
                    "timestamp": datetime.now().isoformat(timespec="seconds"),
                    "modo": self.modo,
                    "distancia_cm": round(distancia_cm, 1),
                    "nivel_pct": round(nivel_pct, 1),
                    "umbral_pct": round(cfg["umbral_pct"], 1),
                    "estado": "ALERTA" if alarma else "NORMAL",
                }
                self._enviar(sock, datos)
                self.detener.wait(INTERVALO_LECTURA_S)

        except Exception as exc:  # Si ocurre un error, se envía el mensaje a la interfaz.
            try:
                self._enviar(sock, {"error": str(exc), "modo": self.modo})
            except OSError:
                pass
        finally:
            if buzzer is not None:
                try:
                    buzzer.off()
                    buzzer.close()
                except Exception:
                    pass
            for dispositivo in (encoder, sensor):
                if dispositivo is not None:
                    try:
                        dispositivo.close()
                    except Exception:
                        pass
            sock.close()


class ReceptorUDP(QThread):
    """Recibe los datos enviados por el hilo de adquisición."""
    medicion_recibida = pyqtSignal(dict)

    def __init__(self) -> None:
        super().__init__()
        self._detener = threading.Event()
        self._socket: socket.socket | None = None

    def run(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket = sock
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((HOST_UDP, PUERTO_UDP))
            sock.settimeout(0.4)
            while not self._detener.is_set():
                try:
                    paquete, _origen = sock.recvfrom(4096)
                except socket.timeout:
                    continue
                except OSError:
                    break
                try:
                    datos = json.loads(paquete.decode("utf-8"))
                    if isinstance(datos, dict):
                        self.medicion_recibida.emit(datos)
                except (UnicodeDecodeError, json.JSONDecodeError):
                    self.medicion_recibida.emit({"error": "Se recibió un paquete UDP inválido."})
        except OSError as exc:
            self.medicion_recibida.emit({"error": f"No se pudo abrir UDP {PUERTO_UDP}: {exc}"})
        finally:
            sock.close()

    def detener(self) -> None:
        self._detener.set()
        if self._socket is not None:
            try:
                self._socket.close()
            except OSError:
                pass
        self.wait(1000)


class Tarjeta(QFrame):
    def __init__(self, titulo: str, valor: str, unidad: str = "") -> None:
        super().__init__()
        self.setObjectName("tarjeta")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        etiqueta = QLabel(titulo.upper())
        etiqueta.setObjectName("tarjetaTitulo")
        self.valor = QLabel(valor)
        self.valor.setObjectName("tarjetaValor")
        detalle = QLabel(unidad)
        detalle.setObjectName("tarjetaUnidad")
        layout.addWidget(etiqueta)
        layout.addWidget(self.valor)
        layout.addWidget(detalle)


class TanqueWidget(QWidget):
    """Dibuja el depósito y muestra el porcentaje de llenado."""
    def __init__(self) -> None:
        super().__init__()
        self.nivel = 0.0
        self.setMinimumSize(190, 270)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def fijar_nivel(self, valor: float) -> None:
        self.nivel = limitar(valor, 0.0, 100.0)
        self.update()

    def paintEvent(self, _evento) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#FFFFFF"))
        ancho = min(118, max(82, self.width() * 0.42))
        alto = min(205, max(150, self.height() * 0.66))
        x = (self.width() - ancho) / 2
        y = 24
        base_y = y + alto
        painter.setPen(QPen(QColor("#24465C"), 3))
        painter.setBrush(QBrush(QColor("#F8FBFC")))
        painter.drawRoundedRect(int(x), int(y), int(ancho), int(alto), 15, 15)
        interior_h = alto - 8
        agua_h = interior_h * self.nivel / 100.0
        agua_y = base_y - 4 - agua_h
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor("#48A8C7")))
        painter.drawRoundedRect(int(x + 4), int(agua_y), int(ancho - 8), int(agua_h), 8, 8)
        painter.setPen(QPen(QColor("#24465C"), 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawLine(int(x + ancho / 2), 7, int(x + ancho / 2), int(y))
        painter.drawLine(int(x + ancho / 2 - 18), 7, int(x + ancho / 2 + 18), 7)
        painter.setPen(QColor("#17384D"))
        painter.setFont(QFont("Arial", 18, QFont.Weight.Bold))
        painter.drawText(0, int(base_y + 35), self.width(), 28, Qt.AlignmentFlag.AlignHCenter, f"{self.nivel:.0f} %")
        painter.setPen(QColor("#657987"))
        painter.setFont(QFont("Arial", 9))
        painter.drawText(0, int(base_y + 55), self.width(), 22, Qt.AlignmentFlag.AlignHCenter, "Nivel estimado")


class GraficoWidget(QWidget):
    """Dibuja las últimas mediciones del nivel de agua."""
    def __init__(self) -> None:
        super().__init__()
        self.valores: deque[float] = deque(maxlen=60)
        self.setMinimumHeight(220)

    def agregar(self, nivel: float) -> None:
        self.valores.append(limitar(nivel, 0.0, 100.0))
        self.update()

    def paintEvent(self, _evento) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#FFFFFF"))
        margen_izq, margen_der, margen_sup, margen_inf = 42, 14, 18, 28
        area = self.rect().adjusted(margen_izq, margen_sup, -margen_der, -margen_inf)
        painter.setFont(QFont("Arial", 8))
        for pct in (0, 25, 50, 75, 100):
            yy = area.bottom() - area.height() * pct / 100
            painter.setPen(QPen(QColor("#E4EBEF"), 1, Qt.PenStyle.DashLine))
            painter.drawLine(area.left(), int(yy), area.right(), int(yy))
            painter.setPen(QColor("#758794"))
            painter.drawText(3, int(yy - 7), 34, 14, Qt.AlignmentFlag.AlignRight, str(pct))
        painter.setPen(QColor("#758794"))
        painter.drawText(4, 11, "Nivel (%)")
        if len(self.valores) >= 2:
            puntos = []
            valores = list(self.valores)
            for i, valor in enumerate(valores):
                xx = area.left() + area.width() * i / (len(valores) - 1)
                yy = area.bottom() - area.height() * valor / 100
                puntos.append((int(xx), int(yy)))
            painter.setPen(QPen(QColor("#2786A6"), 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for inicio, fin in zip(puntos, puntos[1:]):
                painter.drawLine(inicio[0], inicio[1], fin[0], fin[1])
            painter.setBrush(QBrush(QColor("#2786A6")))
            painter.setPen(Qt.PenStyle.NoPen)
            for xx, yy in puntos[-5:]:
                painter.drawEllipse(xx - 3, yy - 3, 6, 6)
        else:
            painter.setPen(QColor("#8A9AA5"))
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter, "Inicia la medición para ver el historial")


class AquaNivelVentana(QMainWindow):
    def __init__(self, modo: str) -> None:
        super().__init__()
        self.modo = modo
        self.configuracion = ConfiguracionCompartida()
        self.hilo_adquisicion: HiloAdquisicion | None = None
        self.evento_detener: threading.Event | None = None
        self.receptor = ReceptorUDP()
        self.receptor.medicion_recibida.connect(self.procesar_mensaje)
        self.receptor.start()
        self.historial: list[dict] = []
        self.estado_anterior: str | None = None
        self.setWindowTitle("AquaNivel | Monitoreo de nivel de agua")
        self.resize(1120, 790)
        self.setMinimumSize(920, 700)
        self._construir_interfaz()
        self._estilos()

    def _construir_interfaz(self) -> None:
        central = QWidget()
        central.setObjectName("fondo")
        self.setCentralWidget(central)
        principal = QVBoxLayout(central)
        principal.setContentsMargins(22, 18, 22, 18)
        principal.setSpacing(12)

        encabezado = QFrame()
        encabezado.setObjectName("encabezado")
        h = QHBoxLayout(encabezado)
        h.setContentsMargins(22, 14, 22, 14)
        izquierda = QVBoxLayout()
        titulo = QLabel("AQUANIVEL")
        titulo.setObjectName("tituloPrincipal")
        subtitulo = QLabel("Sistema de monitoreo de nivel de agua")
        subtitulo.setObjectName("subtitulo")
        izquierda.addWidget(titulo)
        izquierda.addWidget(subtitulo)
        h.addLayout(izquierda)
        h.addStretch(1)
        self.etiqueta_modo = QLabel("SIMULACIÓN · DATOS DE PRUEBA" if self.modo == "sim" else "HARDWARE · SENSORES FÍSICOS")
        self.etiqueta_modo.setObjectName("modo")
        h.addWidget(self.etiqueta_modo, alignment=Qt.AlignmentFlag.AlignVCenter)
        principal.addWidget(encabezado)

        fila_estado = QHBoxLayout()
        etiqueta = QLabel("Estado del depósito")
        etiqueta.setObjectName("seccion")
        fila_estado.addWidget(etiqueta)
        fila_estado.addStretch(1)
        self.estado = QLabel("DETENIDO")
        self.estado.setObjectName("estadoNeutro")
        fila_estado.addWidget(self.estado)
        principal.addLayout(fila_estado)

        metricas = QHBoxLayout()
        self.tarjeta_nivel = Tarjeta("Nivel de agua", "---", "% estimado")
        self.tarjeta_distancia = Tarjeta("Distancia al agua", "---", "cm desde el sensor")
        self.tarjeta_umbral = Tarjeta("Umbral de alerta", "80", "% configurable con encoder")
        metricas.addWidget(self.tarjeta_nivel)
        metricas.addWidget(self.tarjeta_distancia)
        metricas.addWidget(self.tarjeta_umbral)
        principal.addLayout(metricas)

        centro = QHBoxLayout()
        grupo_tanque = QGroupBox("Vista del depósito")
        tanque_layout = QVBoxLayout(grupo_tanque)
        self.tanque = TanqueWidget()
        tanque_layout.addWidget(self.tanque)
        centro.addWidget(grupo_tanque, 1)

        grupo_grafico = QGroupBox("Historial de mediciones")
        grafico_layout = QVBoxLayout(grupo_grafico)
        self.grafico = GraficoWidget()
        grafico_layout.addWidget(self.grafico)
        centro.addWidget(grupo_grafico, 2)

        grupo_eventos = QGroupBox("Registro")
        eventos_layout = QVBoxLayout(grupo_eventos)
        self.registro = QTextEdit()
        self.registro.setReadOnly(True)
        self.registro.setMinimumWidth(190)
        self.registro.setPlaceholderText("Los eventos aparecerán aquí.")
        eventos_layout.addWidget(self.registro)
        centro.addWidget(grupo_eventos, 1)
        principal.addLayout(centro, 1)

        inferior = QHBoxLayout()
        grupo_cal = QGroupBox("Calibración del depósito")
        cal = QGridLayout(grupo_cal)
        cal.addWidget(QLabel("Distancia con depósito vacío (cm)"), 0, 0)
        self.vacio = QDoubleSpinBox()
        self.vacio.setRange(3, 290)
        self.vacio.setDecimals(1)
        self.vacio.setValue(45.0)
        self.vacio.setSingleStep(1.0)
        cal.addWidget(self.vacio, 0, 1)
        cal.addWidget(QLabel("Distancia con depósito lleno (cm)"), 1, 0)
        self.lleno = QDoubleSpinBox()
        self.lleno.setRange(2, 285)
        self.lleno.setDecimals(1)
        self.lleno.setValue(8.0)
        self.lleno.setSingleStep(1.0)
        cal.addWidget(self.lleno, 1, 1)
        self.aplicar_cal = QPushButton("Aplicar calibración")
        self.aplicar_cal.clicked.connect(self.aplicar_calibracion)
        cal.addWidget(self.aplicar_cal, 2, 0, 1, 2)
        inferior.addWidget(grupo_cal, 2)

        grupo_alarma = QGroupBox("Alarma de nivel alto")
        alarma_layout = QVBoxLayout(grupo_alarma)
        umbral_fila = QHBoxLayout()
        umbral_fila.addWidget(QLabel("Activar al llegar a"))
        self.umbral = QSpinBox()
        self.umbral.setRange(int(UMBRAL_MINIMO), int(UMBRAL_MAXIMO))
        self.umbral.setValue(80)
        self.umbral.setSuffix(" %")
        self.umbral.valueChanged.connect(self.cambiar_umbral)
        umbral_fila.addWidget(self.umbral)
        alarma_layout.addLayout(umbral_fila)
        botones_umbral = QHBoxLayout()
        self.menos = QPushButton("− 5 %")
        self.mas = QPushButton("+ 5 %")
        self.menos.clicked.connect(lambda: self.ajustar_umbral(-5))
        self.mas.clicked.connect(lambda: self.ajustar_umbral(5))
        botones_umbral.addWidget(self.menos)
        botones_umbral.addWidget(self.mas)
        alarma_layout.addLayout(botones_umbral)
        ayuda = QLabel("En modo físico, el encoder KY-040 también modifica este umbral.")
        ayuda.setWordWrap(True)
        ayuda.setObjectName("ayuda")
        alarma_layout.addWidget(ayuda)
        inferior.addWidget(grupo_alarma, 2)
        principal.addLayout(inferior)

        if self.modo == "sim":
            grupo_sim = QGroupBox("Control de simulación · no representa una lectura física")
            sim_layout = QHBoxLayout(grupo_sim)
            sim_layout.addWidget(QLabel("Nivel simulado"))
            self.slider_sim = QSlider(Qt.Orientation.Horizontal)
            self.slider_sim.setRange(0, 100)
            self.slider_sim.setValue(45)
            self.slider_sim.valueChanged.connect(self.configuracion.fijar_nivel_simulado)
            sim_layout.addWidget(self.slider_sim, 1)
            self.valor_sim = QLabel("45 %")
            self.slider_sim.valueChanged.connect(lambda v: self.valor_sim.setText(f"{v} %"))
            sim_layout.addWidget(self.valor_sim)
            principal.addWidget(grupo_sim)

        controles = QHBoxLayout()
        self.iniciar = QPushButton("Iniciar medición")
        self.iniciar.setObjectName("botonPrincipal")
        self.iniciar.clicked.connect(self.iniciar_medicion)
        self.detener = QPushButton("Detener")
        self.detener.setEnabled(False)
        self.detener.clicked.connect(self.detener_medicion)
        self.exportar = QPushButton("Exportar CSV")
        self.exportar.clicked.connect(self.exportar_csv)
        controles.addWidget(self.iniciar)
        controles.addWidget(self.detener)
        controles.addStretch(1)
        controles.addWidget(self.exportar)
        principal.addLayout(controles)

        pie = QLabel("KY-050: TRIG GPIO23 / ECHO GPIO24 · KY-040: GPIO27 / GPIO22 · Buzzer: GPIO10 · UDP local: 127.0.0.1:50052")
        pie.setObjectName("pie")
        principal.addWidget(pie)
        self.agregar_evento("Interfaz iniciada.")
        if self.modo == "sim":
            self.agregar_evento("Modo simulación: utiliza el control deslizante para variar el nivel.")
        else:
            self.agregar_evento("Modo hardware: se esperan lecturas del sensor KY-050.")

    def _estilos(self) -> None:
        self.setStyleSheet("""
            QWidget#fondo { background: #edf2f4; color: #233746; font-family: Arial; }
            QFrame#encabezado { background: #17384d; border-radius: 10px; }
            QLabel#tituloPrincipal { color: white; font-size: 25px; font-weight: bold; letter-spacing: 1px; }
            QLabel#subtitulo { color: #c5d8e2; font-size: 11px; }
            QLabel#modo { color: #e7f5f7; background: #2f6374; padding: 8px 12px; border-radius: 8px; font-size: 10px; font-weight: bold; }
            QLabel#seccion { color: #17384d; font-size: 13px; font-weight: bold; }
            QLabel#estadoNeutro { color: #ffffff; background: #667985; padding: 7px 14px; border-radius: 6px; font-weight: bold; }
            QLabel#estadoNormal { color: #ffffff; background: #32836a; padding: 7px 14px; border-radius: 6px; font-weight: bold; }
            QLabel#estadoAlerta { color: #ffffff; background: #b64c42; padding: 7px 14px; border-radius: 6px; font-weight: bold; }
            QFrame#tarjeta { background: white; border: 1px solid #d6e0e4; border-radius: 8px; }
            QLabel#tarjetaTitulo { color: #71838e; font-size: 9px; font-weight: bold; }
            QLabel#tarjetaValor { color: #17384d; font-size: 25px; font-weight: bold; }
            QLabel#tarjetaUnidad { color: #71838e; font-size: 9px; }
            QGroupBox { background: white; border: 1px solid #d6e0e4; border-radius: 8px; margin-top: 10px; padding-top: 10px; font-weight: bold; color: #24465c; }
            QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 5px; }
            QPushButton { background: #e4ebef; color: #24465c; border: 1px solid #c8d5dc; border-radius: 6px; padding: 8px 12px; }
            QPushButton:hover { background: #d6e3e9; }
            QPushButton:disabled { color: #9aa8af; background: #edf1f3; }
            QPushButton#botonPrincipal { background: #247b91; color: white; border: none; font-weight: bold; }
            QPushButton#botonPrincipal:hover { background: #1d6a7e; }
            QDoubleSpinBox, QSpinBox { background: #fbfcfd; border: 1px solid #c8d5dc; border-radius: 4px; padding: 5px; min-width: 80px; }
            QTextEdit { background: #f8fafb; border: 1px solid #e1e8eb; border-radius: 5px; color: #526571; font-family: 'Courier New'; font-size: 9px; }
            QLabel#ayuda { color: #788a94; font-size: 9px; font-weight: normal; }
            QLabel#pie { color: #758791; font-size: 8px; }
            QSlider::groove:horizontal { height: 6px; background: #dce6eb; border-radius: 3px; }
            QSlider::handle:horizontal { background: #247b91; width: 16px; margin: -5px 0; border-radius: 8px; }
        """)

    def agregar_evento(self, texto: str) -> None:
        hora = datetime.now().strftime("%H:%M:%S")
        self.registro.append(f"[{hora}] {texto}")

    def iniciar_medicion(self) -> None:
        if self.hilo_adquisicion is not None and self.hilo_adquisicion.is_alive():
            return
        self.evento_detener = threading.Event()
        self.hilo_adquisicion = HiloAdquisicion(self.modo, self.configuracion, self.evento_detener)
        self.hilo_adquisicion.start()
        self.iniciar.setEnabled(False)
        self.detener.setEnabled(True)
        self.agregar_evento("Adquisición iniciada.")

    def detener_medicion(self) -> None:
        if self.evento_detener is not None:
            self.evento_detener.set()
        if self.hilo_adquisicion is not None:
            self.hilo_adquisicion.join(timeout=2.0)
        self.hilo_adquisicion = None
        self.iniciar.setEnabled(True)
        self.detener.setEnabled(False)
        self.estado.setText("DETENIDO")
        self.estado.setObjectName("estadoNeutro")
        self.estado.style().unpolish(self.estado)
        self.estado.style().polish(self.estado)
        self.agregar_evento("Adquisición detenida.")

    def aplicar_calibracion(self) -> None:
        vacio = self.vacio.value()
        lleno = self.lleno.value()
        if not validar_calibracion(vacio, lleno):
            QMessageBox.warning(
                self, "Calibración incorrecta",
                "La distancia con el depósito vacío debe ser al menos 2 cm mayor que la distancia con el depósito lleno."
            )
            return
        self.configuracion.actualizar_calibracion(vacio, lleno)
        self.agregar_evento(f"Calibración aplicada: vacío {vacio:.1f} cm / lleno {lleno:.1f} cm.")

    def cambiar_umbral(self, valor: int) -> None:
        self.configuracion.fijar_umbral(valor)
        self.tarjeta_umbral.valor.setText(str(valor))

    def ajustar_umbral(self, cambio: int) -> None:
        valor = self.configuracion.ajustar_umbral(cambio)
        self.umbral.blockSignals(True)
        self.umbral.setValue(round(valor))
        self.umbral.blockSignals(False)
        self.tarjeta_umbral.valor.setText(f"{valor:.0f}")
        self.agregar_evento(f"Umbral de alerta ajustado a {valor:.0f} %.")

    def procesar_mensaje(self, datos: dict) -> None:
        if "error" in datos:
            self.agregar_evento("ERROR: " + str(datos["error"]))
            self.estado.setText("ERROR")
            self.estado.setObjectName("estadoAlerta")
            self.estado.style().unpolish(self.estado)
            self.estado.style().polish(self.estado)
            return

        try:
            nivel = float(datos["nivel_pct"])
            distancia = float(datos["distancia_cm"])
            umbral = float(datos["umbral_pct"])
            estado = str(datos["estado"])
        except (KeyError, TypeError, ValueError):
            self.agregar_evento("Se ignoró una medición con formato incorrecto.")
            return

        self.tarjeta_nivel.valor.setText(f"{nivel:.1f}")
        self.tarjeta_distancia.valor.setText(f"{distancia:.1f}")
        self.tarjeta_umbral.valor.setText(f"{umbral:.0f}")
        self.tanque.fijar_nivel(nivel)
        self.grafico.agregar(nivel)
        self.umbral.blockSignals(True)
        self.umbral.setValue(round(umbral))
        self.umbral.blockSignals(False)

        self.historial.append({
            "fecha_hora": datos.get("timestamp", datetime.now().isoformat(timespec="seconds")),
            "modo": datos.get("modo", self.modo),
            "distancia_cm": round(distancia, 1),
            "nivel_pct": round(nivel, 1),
            "umbral_pct": round(umbral, 1),
            "estado": estado,
        })
        self.estado.setText(estado)
        self.estado.setObjectName("estadoAlerta" if estado == "ALERTA" else "estadoNormal")
        self.estado.style().unpolish(self.estado)
        self.estado.style().polish(self.estado)
        if estado != self.estado_anterior:
            self.agregar_evento(
                f"Cambio de estado: {estado} ({nivel:.1f} % / umbral {umbral:.0f} %)."
            )
            self.estado_anterior = estado

    def exportar_csv(self) -> None:
        if not self.historial:
            QMessageBox.information(self, "Sin registros", "Todavía no hay mediciones para exportar.")
            return
        nombre = f"aquanivel_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        ruta, _ = QFileDialog.getSaveFileName(
            self, "Guardar historial", str(Path.home() / nombre), "Archivo CSV (*.csv)"
        )
        if not ruta:
            return
        try:
            with open(ruta, "w", newline="", encoding="utf-8-sig") as archivo:
                campos = ["fecha_hora", "modo", "distancia_cm", "nivel_pct", "umbral_pct", "estado"]
                escritor = csv.DictWriter(archivo, fieldnames=campos)
                escritor.writeheader()
                escritor.writerows(self.historial)
            self.agregar_evento(f"Historial exportado: {ruta}")
            QMessageBox.information(self, "Exportación completada", f"Se guardaron {len(self.historial)} registros.")
        except OSError as exc:
            QMessageBox.critical(self, "Error al exportar", str(exc))

    def closeEvent(self, evento) -> None:
        self.detener_medicion()
        self.receptor.detener()
        evento.accept()


def main() -> int:
    parser = argparse.ArgumentParser(description="AquaNivel: monitoreo de nivel de agua")
    grupo = parser.add_mutually_exclusive_group(required=True)
    grupo.add_argument("--sim", action="store_true", help="Ejecutar simulación sin GPIO")
    grupo.add_argument("--hardware", action="store_true", help="Leer los sensores conectados a la Raspberry Pi")
    args = parser.parse_args()

    app = QApplication(sys.argv)
    ventana = AquaNivelVentana("sim" if args.sim else "hardware")
    ventana.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
