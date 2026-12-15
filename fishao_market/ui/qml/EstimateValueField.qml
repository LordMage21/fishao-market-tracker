import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

RowLayout {
    id: root
    property bool inherited: true
    property string value: ""
    property string resetValue: ""
    property string defaultValue: ""
    property string suffix: ""
    property bool list: false
    property var words: ({})
    signal changed()

    readonly property bool canReset: !sameValue(value, defaultValue)
    readonly property string defaultText: defaultValue.length
        ? defaultValue : (words.exception_none || "žádné")
    readonly property string resetLabel: (words.exception_default || "Výchozí {value}").replace(
        "{value}", defaultText + suffix)

    spacing: 4

    function normalized(text) {
        if (!root.list)
            return String(text)
        return String(text).split(",")
            .map(part => part.trim())
            .filter(part => part.length > 0)
            .join(", ")
    }

    function sameValue(a, b) {
        if (root.list)
            return normalized(a) === normalized(b)
        var left = String(a).trim()
        var right = String(b).trim()
        if (!left.length || !right.length)
            return false
        var leftNumber = Number(left.replace(",", "."))
        var rightNumber = Number(right.replace(",", "."))
        return !isNaN(leftNumber) && !isNaN(rightNumber) && leftNumber === rightNumber
    }

    function setState(inherit, valueText, resetText, defaultValueText) {
        inherited = inherit
        value = valueText
        resetValue = resetText
        defaultValue = defaultValueText
        field.text = valueText
        field.color = inherit ? Theme.muted : Theme.ink
    }

    function setDefault(valueText, defaultValueText) {
        resetValue = valueText
        if (defaultValueText !== undefined)
            defaultValue = defaultValueText
        if (inherited) {
            value = valueText
            field.text = valueText
        }
    }

    function reset() {
        value = defaultValue
        field.text = defaultValue
        if (sameValue(defaultValue, resetValue)) {
            inherited = true
            field.color = Theme.muted
        } else {
            inherited = false
            field.color = Theme.ink
        }
        changed()
    }

    function resetToInherited() {
        inherited = true
        value = resetValue
        field.text = resetValue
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
        objectName: root.objectName.length ? root.objectName + "Input" : ""
        Layout.fillWidth: true
        implicitHeight: 36
        font.pixelSize: 14
        selectByMouse: true
        onTextEdited: {
            root.inherited = root.sameValue(text, root.resetValue)
            root.value = text
            field.color = root.inherited ? Theme.muted : Theme.ink
            root.changed()
        }
        background: Rectangle {
            color: Theme.inputBg
            radius: 7
            border.color: field.activeFocus ? Theme.accent : Theme.inputBorder
            border.width: field.activeFocus ? 2 : 1
        }
    }
    ToolButton {
        id: resetButton
        implicitWidth: 32
        implicitHeight: 32
        text: "\u21BA"
        font.pixelSize: 16
        enabled: root.canReset
        ToolTip.visible: hovered
        ToolTip.text: root.resetLabel
        onClicked: root.reset()
        background: Rectangle {
            radius: width / 2
            color: !resetButton.enabled ? "transparent"
                 : resetButton.hovered ? Theme.mint : Theme.paper
            border.color: resetButton.enabled ? Theme.accent : Theme.line
            border.width: 1
        }
    }
}
