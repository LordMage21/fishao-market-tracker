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
        implicitWidth: 30
        implicitHeight: 36
        text: "▾"
        onClicked: menu.popup()
    }
    Menu {
        id: menu
        y: field.height
        MenuItem {
            text: root.defaultLabel
            onTriggered: {
                root.inherited = true
                root.value = root.defaultValue
                field.text = root.defaultValue
                field.color = Theme.muted
                root.changed()
            }
        }
    }
}
