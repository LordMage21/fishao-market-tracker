import QtQuick

Row {
    id: stars
    required property int rating
    property int maximum: 5
    property int starSize: 13
    property color filledColor: Theme.gold
    property color emptyColor: Theme.starEmpty
    spacing: 1
    Accessible.role: Accessible.StaticText
    Accessible.name: rating + " / " + maximum

    Repeater {
        model: stars.maximum
        Text {
            text: "★"
            font.pixelSize: stars.starSize
            color: index < stars.rating ? stars.filledColor : stars.emptyColor
            Accessible.ignored: true
        }
    }
}
