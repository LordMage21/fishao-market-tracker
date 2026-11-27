import QtQuick
import QtQuick.Controls

Button {
    id: button
    property bool primary: false
    property bool onDark: false
    property string hint: ""
    hoverEnabled: true
    horizontalPadding: 13
    verticalPadding: 7
    implicitHeight: 36
    font.pixelSize: 14
    font.weight: Font.DemiBold
    contentItem: Text {
        text: button.text
        font: button.font
        color: !button.enabled ? "#788d8b" : (button.primary || button.onDark ? "white" : Theme.ink)
        verticalAlignment: Text.AlignVCenter
        horizontalAlignment: Text.AlignHCenter
        elide: Text.ElideRight
    }
    background: Rectangle {
        radius: 7
        color: !button.enabled ? (button.onDark ? "#36545a" : "#eaf0ee")
             : button.primary ? (button.down || button.hovered ? "#085b53" : Theme.teal)
             : button.onDark ? (button.hovered ? "#34575d" : "#254a50")
             : (button.down || button.hovered ? "#e7f3ef" : Theme.paper)
        border.width: button.visualFocus ? 2 : 1
        border.color: button.visualFocus ? (button.onDark ? "#a5f4d5" : Theme.teal)
                    : button.primary ? color : button.onDark ? "#58747a" : Theme.line
    }
    Accessible.name: hint || text
    ToolTip.visible: hint.length > 0 && hovered
    ToolTip.text: hint
    ToolTip.delay: 550
}
