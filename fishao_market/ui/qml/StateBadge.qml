import QtQuick
import QtQuick.Controls

Rectangle {
    id: root
    property string state: ""
    // Qt boundary: QVariantMap of localized strings (Market.words).
    property var words: ({})
    readonly property string text: {
        if (state === "builtin")
            return words.exception_system || "Systémová"
        if (state === "fixed")
            return words.exception_custom || "Vlastní"
        if (state === "builtin_fixed")
            return words.exception_system_custom || "Systémová · Vlastní"
        return ""
    }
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
