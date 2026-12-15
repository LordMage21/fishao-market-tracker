import QtQuick
import QtQuick.Controls

Rectangle {
    id: root
    property string state: ""
    readonly property string text: state === "builtin" ? market.words.exception_system
        : state === "fixed" ? market.words.exception_custom
        : state === "builtin_fixed" ? market.words.exception_system_custom : ""
    visible: text.length > 0
    implicitWidth: label.implicitWidth + 12
    implicitHeight: 18
    radius: height / 2
    color: state === "fixed" ? "#e8eef7" : "#f2eef7"
    border.color: state === "fixed" ? Theme.blue : Theme.violet
    border.width: 1

    Label {
        id: label
        anchors.centerIn: parent
        text: root.text
        color: root.state === "fixed" ? Theme.blue : Theme.violet
        font.pixelSize: 11
        font.weight: Font.DemiBold
    }
    HoverHandler {
        id: hover
    }
    ToolTip.visible: hover.hovered
    ToolTip.text: root.text
}
