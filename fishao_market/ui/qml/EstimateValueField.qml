import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

RowLayout {
    id: root
    property bool inherited: true
    property string defaultValue: ""
    property string defaultLabel: ""
    property string value: ""
    signal changed()

    spacing: 4

    function setState(inherit, valueText, label) {
        inherited = inherit
        value = valueText
        defaultValue = valueText
        defaultLabel = label
        field.text = valueText
        field.color = inherit ? Theme.muted : Theme.ink
    }

    function setDefault(valueText, label) {
        defaultValue = valueText
        defaultLabel = label
        if (inherited) {
            value = valueText
            field.text = valueText
        }
    }

    function resetToDefault() {
        inherited = true
        value = defaultValue
        field.text = defaultValue
        field.color = Theme.muted
        changed()
    }

    function number() {
        return Number(field.text.replace(",", "."))
    }

    function text() {
        return field.text
    }

    TextField {
        id: field
        Layout.fillWidth: true
        implicitHeight: 36
        font.pixelSize: 14
        selectByMouse: true
        onTextEdited: {
            root.inherited = false
            root.value = text
            field.color = Theme.ink
            root.changed()
        }
    }
    ToolButton {
        id: resetButton
        implicitWidth: 32
        implicitHeight: 32
        text: "\u21BA"
        font.pixelSize: 16
        enabled: !root.inherited
        ToolTip.visible: hovered
        ToolTip.text: root.defaultLabel
        onClicked: root.resetToDefault()
        background: Rectangle {
            radius: width / 2
            color: !resetButton.enabled ? "transparent"
                 : resetButton.hovered ? Theme.mint : Theme.paper
            border.color: resetButton.enabled ? Theme.teal : Theme.line
            border.width: 1
        }
    }
}
