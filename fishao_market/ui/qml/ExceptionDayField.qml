import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Date field for the estimate-exception editor with the same three-layer
// contract (default / built-in / user) as EstimateValueField and BaitPickerField.
RowLayout {
    id: root
    property bool inherited: true
    property string value: ""
    property string resetValue: ""
    property string defaultValue: ""
    // Qt boundary: QVariantMap of localized strings (Market.words).
    property var words: ({})
    signal changed()

    readonly property bool canReset: value !== defaultValue
    readonly property string resetLabel: words.exception_effective_from_reset
        || "Výchozí (bez omezení)"

    spacing: 4

    function setState(inherit, valueText, resetText, defaultValueText) {
        inherited = inherit
        value = valueText || ""
        resetValue = resetText || ""
        defaultValue = defaultValueText || ""
    }

    function applyValue(next) {
        value = next || ""
        inherited = value === resetValue
        changed()
    }

    function reset() {
        applyValue(defaultValue)
    }

    function closePicker() {
        dayField.closePicker()
    }

    DayField {
        id: dayField
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        buttonObjectName: root.objectName.length ? root.objectName + "Button" : "dayFieldButton"
        dialogObjectName: root.objectName.length ? root.objectName + "Dialog" : "dayFieldDialog"
        defaultButtonObjectName: root.objectName.length ? root.objectName + "DefaultButton" : "dayDefaultButton"
        words: root.words
        value: root.value
        mutedValue: root.inherited
        allowClear: false
        forbidSundays: false
        fieldLabel: root.words.exception_effective_from || "Platí od"
        placeholder: root.words.exception_effective_from_all || "Bez omezení"
        onPicked: day => root.applyValue(day)
        onCleared: root.applyValue("")
    }

    ToolButton {
        id: resetButton
        objectName: root.objectName.length ? root.objectName + "Reset" : ""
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
