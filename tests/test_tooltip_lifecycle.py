"""Testes de ciclo de vida do RoundedToolTipController e _RoundedToolTipBubble (Windows/Linux)."""

from __future__ import annotations

import contextlib
import io
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QObject, QPoint, qInstallMessageHandler
from PySide6.QtGui import QHelpEvent
from PySide6.QtWidgets import QApplication, QFrame, QPushButton, QWidget

try:
    import shiboken6
except ImportError:  # pragma: no cover
    shiboken6 = None  # type: ignore[assignment]

from mdnotes.tooltip import RoundedToolTipController, get_tooltip_controller, hide_global_tooltip


class TooltipLifecycleRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def test_deleted_cpp_bubble_and_widget_teardown_emit_no_shiboken_errors(self) -> None:
        captured_qt: list[str] = []

        def _qt_handler(_mode, _ctx, message: str) -> None:
            captured_qt.append(str(message))

        prev_handler = qInstallMessageHandler(_qt_handler)
        stderr_buf = io.StringIO()
        ctrl = RoundedToolTipController()
        try:
            with contextlib.redirect_stderr(stderr_buf):
                host = QWidget()
                btn = QPushButton("Pen", host)
                btn.setToolTip("Pen (P)")
                host.show()
                QApplication.processEvents()

                ctrl.attach_tree(host)
                self.assertGreaterEqual(len(ctrl._attached), 2)

                # 1) Exibe _RoundedToolTipBubble em evento real de Tooltip
                tip_ev = QHelpEvent(QEvent.Type.ToolTip, QPoint(6, 6), QPoint(120, 120))
                self.assertTrue(QApplication.sendEvent(btn, tip_ev))
                self.assertTrue(ctrl.bubble.isVisible())

                # 2) Simula Qt no Windows deletando a janela top-level _RoundedToolTipBubble
                # antes dos widgets e filtros serem destruídos
                if shiboken6 is not None:
                    shiboken6.delete(ctrl._bubble)
                    self.assertFalse(shiboken6.isValid(ctrl._bubble))

                # Eventos de saída/ocultação/desativação NÃO podem disparar erro de shiboken
                QApplication.sendEvent(btn, QEvent(QEvent.Type.Leave))
                QApplication.sendEvent(btn, QEvent(QEvent.Type.Hide))
                QApplication.sendEvent(host, QEvent(QEvent.Type.WindowDeactivate))

                # Novo tooltip recria a bolha sob demanda de forma limpa
                tip_ev2 = QHelpEvent(QEvent.Type.ToolTip, QPoint(6, 6), QPoint(130, 130))
                self.assertTrue(QApplication.sendEvent(btn, tip_ev2))
                self.assertTrue(ctrl.bubble.isVisible())

                # 3) Destrói o widget pai via deleteLater + processEvents
                host.close()
                host.deleteLater()
                QApplication.processEvents()

                # 4) Uninstall remove eventFilter de qualquer widget remanescente
                ctrl.uninstall()
                self.assertEqual(len(ctrl._attached), 0)

                # 5) Novos QObject, QWidget e QFrame recebem eventos sem filtro pendurado
                obj = QObject()
                w = QWidget()
                frame = QFrame(w)
                w.show()
                QApplication.sendEvent(obj, QEvent(QEvent.Type.Timer))
                QApplication.sendEvent(frame, QEvent(QEvent.Type.Leave))
                QApplication.sendEvent(w, QEvent(QEvent.Type.Hide))
                w.close()
                w.deleteLater()
                QApplication.processEvents()

                # 6) Controlador global: uninstall + hide_global_tooltip não recria no teardown
                gctrl = get_tooltip_controller()
                gctrl.show_tooltip(QPoint(100, 100), "Global tip")
                if shiboken6 is not None and gctrl._bubble is not None:
                    shiboken6.delete(gctrl._bubble)
                hide_global_tooltip()
                gctrl.uninstall()
                hide_global_tooltip()
        finally:
            qInstallMessageHandler(prev_handler)
            ctrl.uninstall()

        combined = "\n".join(captured_qt) + "\n" + stderr_buf.getvalue()
        for forbidden in (
            "Error calling Python override",
            "libshiboken",
            "Internal C++ object",
        ):
            self.assertNotIn(forbidden, combined, msg=f"Erro inesperado capturado:\n{combined}")


if __name__ == "__main__":
    unittest.main()
