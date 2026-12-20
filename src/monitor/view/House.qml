/*
    SPDX-FileCopyrightText: 2026 PixelEnhance Labs
    SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
*/

import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

import org.kde.kdenlive as K

// The house is a mode of the project monitor. Each control is one editorial act.
Item {
    id: house
    objectName: "pixelcutHouse"
    required property K.MonitorProxy controller

    property string programTitle: "Tonight"
    property string programTone: ""
    property string programLength: ""
    property string programActs: ""
    property string floorCard: ""
    property string criticCard: ""
    property bool lightsDown: false
    property int duration: -1 // last seekable frame, supplied by VideoWidget
    property int volume: 0
    property int lastVolume: 100
    property string statusMessage: ""
    property bool criticBusy: false
    property bool rendering: false
    property var lines: []
    readonly property bool playing: controller.speed !== 0
    readonly property bool playable: duration >= 0
    readonly property bool validZone: controller.zoneIn >= 0 && controller.zoneIn <= duration && controller.zoneOut > controller.zoneIn
    readonly property int frame: Math.max(0, Math.min(duration, controller.position))
    readonly property int viewType: lightsDown ? K.SceneType.MonitorSceneDefault : K.SceneType.MonitorSceneHouse
    onPlayingChanged: if (playing) lightsDown = true
    onVolumeChanged: if (volume > 0) lastVolume = volume
    function fitPicture() {
        controller.rulerHeight = Math.max(0, transport.height - controller.rulerHeight)
    }
    Component.onCompleted: fitPicture()

    signal takeSeat()
    signal holdPause()
    signal dropBeat()
    signal askCritic()
    signal acceptLine(int index)
    signal refuseCard()
    signal premiere()
    signal playPause()
    signal seekFrame(int frame)
    signal loopZone()
    signal fullScreen()
    signal changeVolume(int level)
    signal showProgram()

    component HouseButton: Button {
        id: button
        property bool primary: false
        property string hint: text
        hoverEnabled: true
        focusPolicy: Qt.StrongFocus
        implicitHeight: 30
        horizontalPadding: 6
        Accessible.name: hint
        ToolTip.visible: hovered && hint !== text
        ToolTip.text: hint
        ToolTip.delay: 400
        opacity: enabled ? 1 : 0.45
        contentItem: Text {
            text: button.text
            color: button.primary ? "#29141b" : "#fae9c6"
            font.pixelSize: 12
            font.weight: button.primary ? Font.DemiBold : Font.Medium
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
        }
        background: Rectangle {
            radius: 5
            color: button.primary ? (button.down ? "#cc995d" : button.hovered ? "#ffe4b2" : "#efc98d")
                                  : (button.down ? "#7d3a43" : button.hovered ? "#64313c" : "#43212b")
            border.width: button.visualFocus ? 2 : 1
            border.color: button.visualFocus ? "white" : button.primary ? "#efc98d" : "#81515a"
        }
    }

    Rectangle {
        anchors.fill: parent
        color: "#2a1218"
        opacity: house.lightsDown ? 0 : 1
        Behavior on opacity { NumberAnimation { duration: 180 } }
    }

    Rectangle {
        id: curtain
        anchors.top: parent.top
        anchors.left: parent.left
        anchors.right: parent.right
        height: house.lightsDown ? 0 : Math.min(16, parent.height * 0.04)
        color: "#6e1d2a"
        z: 2
        Behavior on height { NumberAnimation { duration: 180 } }
    }

    Flickable {
        id: programScroll
        z: 1
        visible: !house.lightsDown
        anchors.top: curtain.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: transport.top
        anchors.margins: 8
        contentWidth: width
        contentHeight: program.implicitHeight
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar { }
        clip: true

    Column {
        id: program
        spacing: 5
        width: Math.max(0, Math.min(programScroll.width - 16, 520))
        anchors.horizontalCenter: parent.horizontalCenter

        Text {
            width: parent.width
            horizontalAlignment: Text.AlignHCenter
            color: "#f2d7a2"
            font.family: "Georgia"
            font.pixelSize: programScroll.height < 240 ? 20 : 27
            elide: Text.ElideRight
            textFormat: Text.PlainText
            text: house.programTitle
        }
        Text {
            width: parent.width
            horizontalAlignment: Text.AlignHCenter
            color: "#e7c98a"
            font.family: "Georgia"
            font.pixelSize: 13
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            text: [house.programTone, house.programLength, house.programActs].filter(s => s.length).join("   ·   ")
            visible: text.length > 0
        }
        GridLayout {
            width: parent.width
            columns: width < 260 ? 1 : width < 405 ? 2 : 3
            columnSpacing: 6
            rowSpacing: 6
            HouseButton { Layout.fillWidth: true; primary: true; text: "Take your seat"; enabled: house.validZone; onClicked: house.takeSeat() }
            HouseButton { Layout.fillWidth: true; text: "Spotlight"; enabled: house.playable; onClicked: house.lightsDown = true }
            HouseButton { Layout.fillWidth: true; text: house.rendering ? "Rendering…" : "Premiere"; enabled: house.playable && !house.rendering; onClicked: house.premiere() }
            HouseButton { Layout.fillWidth: true; text: "Hold this pause"; enabled: house.playable; onClicked: house.holdPause() }
            HouseButton { Layout.fillWidth: true; text: "Drop this beat"; enabled: house.playable; onClicked: house.dropBeat() }
            HouseButton {
                Layout.fillWidth: true
                text: house.criticBusy ? "Reading…" : "The critic's card"
                enabled: house.playable && !house.criticBusy && !house.lines.length
                onClicked: house.askCritic()
            }
        }
        Repeater {
            model: house.lines
            delegate: RowLayout {
                required property string modelData
                required property int index
                width: program.width
                Text {
                    Layout.fillWidth: true
                    color: "#f6ecd8"
                    wrapMode: Text.Wrap
                    textFormat: Text.PlainText
                    text: parent.modelData
                }
                HouseButton { text: "Accept"; onClicked: house.acceptLine(parent.index) }
            }
        }
        HouseButton {
            visible: house.lines.length > 0
            anchors.horizontalCenter: parent.horizontalCenter
            text: "Refuse card"
            onClicked: house.refuseCard()
        }
        Text {
            width: parent.width
            visible: house.floorCard.length > 0
            color: "#c4a574"
            font.family: "Georgia"
            font.pixelSize: 13
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            text: "On the cutting room floor\n" + house.floorCard
        }
        Text {
            width: parent.width
            visible: house.criticCard.length > 0
            color: "#f6ecd8"
            font.family: "Georgia"
            font.pixelSize: 15
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            text: house.criticCard
        }
    }
    }

    Rectangle {
        id: transport
        z: 3
        color: "#ef1c1016"
        width: parent.width
        height: controls.implicitHeight + 10
        onHeightChanged: house.fitPicture()
        anchors.bottom: parent.bottom
        ColumnLayout {
            id: controls
            anchors.fill: parent
            anchors.margins: 5
            spacing: 3
            Text {
                Layout.fillWidth: true
                color: "#f2d7a2"
                horizontalAlignment: Text.AlignHCenter
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                text: !house.playable ? "Add a clip to the timeline to play." : house.statusMessage
                visible: text.length > 0
            }
            RowLayout {
                Layout.fillWidth: true
                Text { color: "#f2d7a2"; font: K.UiUtils.fixedFont; text: house.controller.toTimecode(house.frame) }
                HouseSlider {
                    objectName: "houseSeek"
                    Layout.fillWidth: true
                    Layout.minimumWidth: 24
                    implicitHeight: 22
                    Accessible.name: "Playhead"
                    enabled: house.duration > 0
                    from: 0
                    to: Math.max(0, house.duration)
                    value: house.frame
                    stepSize: 1
                    onMoved: house.seekFrame(Math.round(value))
                }
                Text {
                    visible: transport.width > 290
                    color: "#e7c98a"
                    font: K.UiUtils.fixedFont
                    text: house.controller.toTimecode(Math.max(0, house.duration + 1))
                }
            }
            Flow {
                Layout.fillWidth: true
                spacing: 4
                HouseButton { text: house.playing ? "Pause" : "Play"; primary: true; width: 49; enabled: house.playable; onClicked: house.playPause() }
                HouseButton { text: "Stop"; enabled: house.playable; onClicked: house.seekFrame(0) }
                HouseButton { text: "−1"; hint: "Previous frame"; enabled: house.frame > 0; onClicked: house.seekFrame(house.frame - 1) }
                HouseButton { text: "+1"; hint: "Next frame"; enabled: house.frame < house.duration; onClicked: house.seekFrame(house.frame + 1) }
                HouseButton { text: "End"; hint: "Last frame"; enabled: house.playable; onClicked: house.seekFrame(house.duration) }
                HouseButton { text: "Loop"; hint: "Loop zone"; enabled: house.validZone; onClicked: house.loopZone() }
                HouseButton { text: "Program"; visible: house.lightsDown; onClicked: house.showProgram() }
                HouseButton { text: "Full"; hint: "Toggle full screen"; onClicked: house.fullScreen() }
                HouseButton { text: house.volume === 0 ? "Unmute" : "Mute"; onClicked: house.changeVolume(house.volume === 0 ? house.lastVolume : 0) }
                HouseSlider {
                    objectName: "houseVolume"
                    Accessible.name: "Monitor volume"
                    width: 56
                    height: 30
                    from: 0
                    to: 100
                    value: house.volume
                    stepSize: 1
                    onMoved: house.changeVolume(Math.round(value))
                }
            }
        }
    }

    component HouseSlider: Slider {
        id: slider
        padding: 3
        background: Rectangle {
            x: slider.leftPadding
            y: (slider.height - height) / 2
            width: slider.availableWidth
            height: 4
            radius: 2
            color: "#88535c"
            Rectangle {
                width: slider.visualPosition * parent.width
                height: parent.height
                radius: 2
                color: "#efc98d"
            }
        }
        handle: Rectangle {
            x: slider.leftPadding + slider.visualPosition * (slider.availableWidth - width)
            y: (slider.height - height) / 2
            width: 12
            height: 12
            radius: 6
            color: slider.pressed ? "white" : "#f7d8a4"
            border.color: slider.visualFocus ? "white" : "#ad824f"
        }
    }
}
