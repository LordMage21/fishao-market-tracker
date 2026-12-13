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
        color: !button.enabled ? (button.onDark ? Theme.headerMuted : Theme.buttonDisabledText)
             : button.primary ? Theme.primaryText
             : button.onDark ? Theme.headerInk : Theme.ink
        verticalAlignment: Text.AlignVCenter
        horizontalAlignment: Text.AlignHCenter
        elide: Text.ElideRight
    }
    background: Rectangle {
        radius: 7
        color: !button.enabled ? (button.onDark ? Theme.buttonDarkDisabledBg : Theme.buttonDisabledBg)
             : button.primary ? (button.down || button.hovered ? Theme.tealHover : Theme.teal)
             : button.onDark ? (button.hovered ? Theme.headerButtonHover : Theme.headerButtonBg)
             : (button.down || button.hovered ? Theme.buttonHover : Theme.paper)
        border.width: button.visualFocus ? 2 : 1
        border.color: button.visualFocus ? (button.onDark ? Theme.focusRingDark : Theme.teal)
                    : button.primary ? Theme.teal
                    : button.onDark ? Theme.headerButtonBorder : Theme.line
    }
    Accessible.name: hint || text
    ToolTip.visible: hint.length > 0 && hovered
    ToolTip.text: hint
    ToolTip.delay: 550
}
