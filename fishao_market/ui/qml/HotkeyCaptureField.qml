import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import FishaoMarket 1.0

ColumnLayout {
    id: field
    required property Market ctrl
    property string defaultHotkey: "Ctrl+Alt+H"
    property bool capturing: false
    property string localError: ""
    // Qt boundary: QVariantMap of localized strings (Market.words).
    readonly property var words: ctrl && ctrl.words ? ctrl.words : ({})
    readonly property string currentHotkey: ctrl && ctrl.hudHotkey ? ctrl.hudHotkey : defaultHotkey
    readonly property bool portalManaged: ctrl ? ctrl.hudHotkeyPortalManaged : false
    readonly property string errorText: localError.length > 0
                                        ? localError
                                        : (ctrl && ctrl.hudHotkeyError ? ctrl.hudHotkeyError : "")

    spacing: 4

    function w(key, fallback) {
        var value = words ? words[key] : undefined
        return (value !== undefined && value !== null && String(value).length > 0) ? value : fallback
    }

    function startCapture() {
        localError = ""
        capturing = true
        if (ctrl) ctrl.setHotkeyCaptureActive(true)
        captureBox.forceActiveFocus()
    }

    function stopCapture() {
        if (!capturing) return
        capturing = false
        if (ctrl) ctrl.setHotkeyCaptureActive(false)
    }

    function cancelCapture() {
        localError = ""
        stopCapture()
    }

    function keyNameFromEvent(key) {
        if (key >= Qt.Key_A && key <= Qt.Key_Z)
            return String.fromCharCode(65 + (key - Qt.Key_A))
        if (key >= Qt.Key_0 && key <= Qt.Key_9)
            return String.fromCharCode(48 + (key - Qt.Key_0))
        if (key >= Qt.Key_F1 && key <= Qt.Key_F12)
            return "F" + String(1 + (key - Qt.Key_F1))
        if (key === Qt.Key_Insert) return "Insert"
        if (key === Qt.Key_Pause) return "Pause"
        if (key === Qt.Key_Home) return "Home"
        if (key === Qt.Key_End) return "End"
        if (key === Qt.Key_PageUp) return "PageUp"
        if (key === Qt.Key_PageDown) return "PageDown"
        return ""
    }

    function isModifierOnly(key) {
        return key === Qt.Key_Control || key === Qt.Key_Shift
            || key === Qt.Key_Alt || key === Qt.Key_AltGr
            || key === Qt.Key_Meta || key === Qt.Key_Super_L
            || key === Qt.Key_Super_R
    }

    function handleCapturedKey(event) {
        if (!capturing) return
        if (event.key === Qt.Key_Escape) {
            localError = ""
            stopCapture()
            event.accepted = true
            return
        }
        if (isModifierOnly(event.key)) {
            event.accepted = true
            return
        }
        var mainKey = keyNameFromEvent(event.key)
        event.accepted = true
        if (mainKey.length === 0) {
            localError = w("hud_hotkey_invalid", "Invalid keyboard shortcut.")
            stopCapture()
            return
        }
        var parts = []
        if (event.modifiers & Qt.ControlModifier) parts.push("Ctrl")
        if (event.modifiers & Qt.AltModifier) parts.push("Alt")
        if (event.modifiers & Qt.ShiftModifier) parts.push("Shift")
        parts.push(mainKey)
        var combo = parts.join("+")
        localError = ""
        stopCapture()
        if (ctrl && !ctrl.setHudHotkey(combo))
            localError = ctrl.hudHotkeyError || w("hud_hotkey_invalid", "Invalid keyboard shortcut.")
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: 8

        Rectangle {
            id: captureBox
            objectName: "hudHotkeyBox"
            Layout.fillWidth: true
            Layout.minimumWidth: 160
            implicitHeight: 36
            radius: 7
            color: field.capturing ? Theme.mint : Theme.inputBg
            border.width: field.capturing ? 2 : 1
            border.color: field.capturing ? Theme.accent
                        : field.errorText.length > 0 ? Theme.down
                        : Theme.inputBorder
            focus: field.capturing
            activeFocusOnTab: true
            Accessible.name: field.w("settings_hud_hotkey", "HUD keyboard shortcut") + ": " + field.currentHotkey

            Keys.onPressed: (event) => field.handleCapturedKey(event)
            onActiveFocusChanged: {
                if (!activeFocus && field.capturing && !captureButton.pressed)
                    field.stopCapture()
            }

            Label {
                objectName: "hudHotkeyValue"
                anchors.fill: parent
                anchors.leftMargin: 12
                anchors.rightMargin: 12
                verticalAlignment: Text.AlignVCenter
                text: field.capturing
                      ? field.w("settings_hud_hotkey_press", "Press a new combination… (Esc cancels)")
                      : field.currentHotkey
                color: field.capturing ? Theme.accent : Theme.ink
                font.pixelSize: 13
                font.weight: field.capturing ? Font.Medium : Font.DemiBold
                elide: Text.ElideRight
            }

            MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: if (!field.capturing) field.startCapture()
            }
        }

        ActionButton {
            id: captureButton
            objectName: "hudHotkeyCaptureButton"
            // Do not steal activeFocus from captureBox on mouse press while capturing,
            // otherwise onActiveFocusChanged stops capture before onClicked fires.
            focusPolicy: field.capturing ? Qt.NoFocus : Qt.StrongFocus
            text: field.capturing
                  ? field.w("settings_hud_hotkey_cancel", "Cancel")
                  : field.w("settings_hud_hotkey_change", "Change shortcut")
            onClicked: {
                if (field.capturing) {
                    field.cancelCapture()
                } else {
                    field.startCapture()
                }
            }
        }

        ActionButton {
            objectName: "hudHotkeyResetButton"
            text: field.w("exception_reset", "Reset")
            enabled: field.currentHotkey !== field.defaultHotkey
            onClicked: {
                field.localError = ""
                field.stopCapture()
                if (field.ctrl) field.ctrl.resetHudHotkey()
            }
        }
    }

    Label {
        objectName: "hudHotkeyError"
        Layout.fillWidth: true
        visible: field.errorText.length > 0
        text: field.errorText
        color: Theme.down
        font.pixelSize: 12
        wrapMode: Text.Wrap
    }

    RowLayout {
        Layout.fillWidth: true
        visible: field.portalManaged
        spacing: 8
        Label {
            Layout.fillWidth: true
            text: field.w("settings_hud_hotkey_portal_note", "On Wayland the system compositor manages the final shortcut.")
            color: Theme.muted
            font.pixelSize: 12
            wrapMode: Text.Wrap
        }
        ActionButton {
            objectName: "hudHotkeyPortalButton"
            text: field.w("settings_hud_hotkey_portal_open", "Open system dialog…")
            onClicked: if (field.ctrl) field.ctrl.configureWaylandHotkey()
        }
    }

    Component.onDestruction: stopCapture()
}
