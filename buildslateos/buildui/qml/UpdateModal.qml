import QtQuick

Item {
    id: root
    property int windowX: -1
    property int windowY: -1
    property int windowWidth: 1440
    property int windowHeight: 860

    visible: shell.updateModalOpen
    anchors.fill: parent
    z: 96
    focus: visible

    property int focusIdx: 0 // 0 = Primary action, 1 = Secondary action

    onVisibleChanged: {
        if (visible) {
            focusIdx = 0
        }
    }

    Connections {
        target: shell
        function onUpdateChanged() {
            if (root.visible && !shell.updateChecking && !shell.updateLaunching) {
                root.focusIdx = 0
            }
        }
        function onPadAction(action) {
            if (!root.visible)
                return
            root._handleNav(action)
        }
    }

    function _triggerPrimary() {
        if (shell.updateChecking || shell.updateLaunching)
            return
        if (shell.updateError.length > 0) {
            shell.checkForUpdates()
            return
        }
        if (shell.updateAvailable) {
            shell.startUpdateAndRestart(root.windowX, root.windowY, root.windowWidth, root.windowHeight)
            return
        }
        // Up-to-date state: primary button is Close
        shell.closeUpdateModal()
    }

    function _triggerSecondary() {
        if (shell.updateLaunching)
            return
        if (shell.updateChecking || shell.updateError.length > 0 || shell.updateAvailable) {
            shell.closeUpdateModal()
            return
        }
        // Up-to-date state: secondary button is Reinstall Latest (if download URL present)
        if (shell.updateCanInstall) {
            shell.startUpdateAndRestart(root.windowX, root.windowY, root.windowWidth, root.windowHeight)
        } else {
            shell.closeUpdateModal()
        }
    }

    function _handleNav(action) {
        if (shell.updateLaunching)
            return
        if (action === "left") {
            root.focusIdx = 0
        } else if (action === "right") {
            root.focusIdx = 1
        } else if (action === "up") {
            notesFlick.contentY = Math.max(0, notesFlick.contentY - 64)
        } else if (action === "down") {
            var maxY = Math.max(0, notesFlick.contentHeight - notesFlick.height)
            notesFlick.contentY = Math.min(maxY, notesFlick.contentY + 64)
        } else if (action === "b") {
            shell.closeUpdateModal()
        } else if (action === "a") {
            if (root.focusIdx === 0) {
                root._triggerPrimary()
            } else {
                root._triggerSecondary()
            }
        }
    }

    Keys.onEscapePressed: {
        if (!shell.updateLaunching)
            shell.closeUpdateModal()
    }
    Keys.onLeftPressed: root.focusIdx = 0
    Keys.onRightPressed: root.focusIdx = 1
    Keys.onUpPressed: root._handleNav("up")
    Keys.onDownPressed: root._handleNav("down")
    Keys.onReturnPressed: root._handleNav("a")
    Keys.onEnterPressed: root._handleNav("a")
    Keys.onSpacePressed: root._handleNav("a")
    Keys.onBackspacePressed: {
        if (!shell.updateLaunching)
            shell.closeUpdateModal()
    }

    // Scrim
    Rectangle {
        anchors.fill: parent
        color: Qt.rgba(0.02, 0.03, 0.06, 0.86)
        MouseArea {
            anchors.fill: parent
            onClicked: {
                if (!shell.updateLaunching)
                    shell.closeUpdateModal()
            }
        }
    }

    // Dialog Surface
    Rectangle {
        anchors.centerIn: parent
        width: Math.min(parent.width - 64, 650)
        height: Math.min(parent.height - 64, modalCol.implicitHeight + 52)
        radius: 20
        color: shell.surfaceColor
        border.width: 2
        border.color: shell.updateError.length > 0 ? "#f87171" : shell.accentColor

        MouseArea { anchors.fill: parent }

        Column {
            id: modalCol
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: 26
            spacing: 14

            // Header
            Column {
                width: parent.width
                spacing: 4

                Text {
                    width: parent.width
                    text: shell.updateChecking
                          ? "Checking for Updates\u2026"
                          : (shell.updateLaunching
                             ? "Starting Animated Updater\u2026"
                             : (shell.updateError.length > 0
                                ? "Update Check Failed"
                                : (shell.updateAvailable
                                   ? "Update Available — Download & Restart?"
                                   : "BuildSlateOS Is Up to Date")))
                    color: shell.fgColor
                    font.pixelSize: 22
                    font.weight: Font.Bold
                    wrapMode: Text.WordWrap
                }

                Text {
                    width: parent.width
                    text: "GitHub Repository: " + shell.updateRepoUrl
                    color: shell.accentColor
                    font.pixelSize: 12
                    font.weight: Font.Medium
                    wrapMode: Text.WrapAnywhere
                }
            }

            // Busy Spinner Box (Checking or Launching Splash)
            Rectangle {
                visible: shell.updateChecking || shell.updateLaunching
                width: parent.width
                height: 112
                radius: 14
                color: shell.baseColor
                border.width: 1
                border.color: shell.glassBorderColor

                Row {
                    anchors.centerIn: parent
                    spacing: 16

                    Item {
                        width: 40
                        height: 40
                        anchors.verticalCenter: parent.verticalCenter

                        Rectangle {
                            anchors.fill: parent
                            radius: 20
                            color: "transparent"
                            border.width: 3
                            border.color: Qt.rgba(1, 1, 1, 0.14)
                        }

                        Item {
                            anchors.fill: parent
                            RotationAnimation on rotation {
                                from: 0
                                to: 360
                                duration: 1100
                                loops: Animation.Infinite
                                running: root.visible && (shell.updateChecking || shell.updateLaunching)
                            }
                            Rectangle {
                                width: 10
                                height: 10
                                radius: 5
                                anchors.horizontalCenter: parent.horizontalCenter
                                anchors.top: parent.top
                                anchors.topMargin: -2
                                color: shell.accentColor
                            }
                        }
                    }

                    Column {
                        anchors.verticalCenter: parent.verticalCenter
                        spacing: 4
                        Text {
                            text: shell.updateLaunching
                                  ? "Opening animated updating splashscreen\u2026"
                                  : "Contacting github.com/LocalEClown/BuildSlateOS\u2026"
                            color: shell.fgColor
                            font.pixelSize: 14
                            font.weight: Font.DemiBold
                        }
                        Text {
                            text: shell.updateLaunching
                                  ? "BuildSlateOS will close, update, and restart seamlessly in the background."
                                  : "Checking latest GitHub release and branch commits."
                            color: shell.fg2Color
                            font.pixelSize: 12
                        }
                    }
                }
            }

            // Error Details Box
            Rectangle {
                visible: !shell.updateChecking && !shell.updateLaunching && shell.updateError.length > 0
                width: parent.width
                height: errTxt.implicitHeight + 28
                radius: 12
                color: "#2a1414"
                border.width: 1
                border.color: "#f87171"

                Text {
                    id: errTxt
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: 14
                    text: shell.updateError
                    color: "#fecaca"
                    font.pixelSize: 12
                    wrapMode: Text.WordWrap
                }
            }

            // Result Summary Box (Update Available or Up to Date)
            Rectangle {
                visible: !shell.updateChecking && !shell.updateLaunching && shell.updateError.length === 0
                width: parent.width
                height: resCol.implicitHeight + 24
                radius: 14
                color: shell.baseColor
                border.width: 1
                border.color: shell.updateAvailable ? shell.accentColor : shell.glassBorderColor

                Column {
                    id: resCol
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: 14
                    spacing: 8

                    Text {
                        width: parent.width
                        text: shell.updateReleaseName.length > 0 ? shell.updateReleaseName : shell.updateStatusText
                        color: shell.updateAvailable ? shell.accentColor : "#4ade80"
                        font.pixelSize: 14
                        font.weight: Font.Bold
                        wrapMode: Text.WordWrap
                    }

                    Text {
                        width: parent.width
                        text: "Installed: " + shell.versionLabel
                              + "   \u2192   GitHub: " + shell.updateRemoteLabel
                              + (shell.updateSizeLabel.length > 0 ? ("   \u00b7   Size: " + shell.updateSizeLabel) : "")
                        color: shell.fgColor
                        font.pixelSize: 12
                        font.weight: Font.DemiBold
                        wrapMode: Text.WordWrap
                    }

                    Text {
                        visible: shell.updatePublishedAt.length > 0
                        width: parent.width
                        text: "Published: " + shell.updatePublishedAt
                        color: shell.fg2Color
                        font.pixelSize: 11
                    }

                    Rectangle {
                        visible: shell.updateReleaseNotes.length > 0
                        width: parent.width
                        height: Math.min(148, Math.max(54, notesText.implicitHeight + 18))
                        radius: 10
                        color: Qt.rgba(1, 1, 1, 0.04)
                        border.width: 1
                        border.color: shell.glassBorderColor
                        clip: true

                        Flickable {
                            id: notesFlick
                            anchors.fill: parent
                            anchors.margins: 9
                            contentWidth: width
                            contentHeight: notesText.implicitHeight
                            clip: true

                            Text {
                                id: notesText
                                width: parent.width
                                text: shell.updateReleaseNotes
                                color: shell.fg2Color
                                font.pixelSize: 11
                                wrapMode: Text.WordWrap
                            }
                        }
                    }
                }
            }

            // Explanation of Seamless Splashscreen Restart
            Text {
                visible: !shell.updateChecking && !shell.updateLaunching && shell.updateError.length === 0 && shell.updateAvailable
                width: parent.width
                text: "Would you like to download this update and restart? BuildSlateOS will open an animated updating splashscreen so the app can close, install with rollback backup, and restart in the background without dropping you out to the desktop."
                color: shell.fg2Color
                font.pixelSize: 12
                wrapMode: Text.WordWrap
            }

            // Action Buttons (Gamepad Left/Right + A/B, Keyboard, Mouse)
            Row {
                visible: !shell.updateLaunching
                spacing: 12

                // Primary Action Button (focusIdx === 0)
                Rectangle {
                    visible: !shell.updateChecking
                    height: 44
                    width: priTxt.implicitWidth + 32
                    radius: 11
                    color: root.focusIdx === 0 ? shell.accentColor : shell.glassColor
                    border.width: root.focusIdx === 0 ? 2 : 1
                    border.color: root.focusIdx === 0 ? "#ffffff" : shell.accentColor

                    Text {
                        id: priTxt
                        anchors.centerIn: parent
                        text: shell.updateError.length > 0
                              ? "Retry Check (A)"
                              : (shell.updateAvailable
                                 ? "Download, Update & Restart (A)"
                                 : "Close (A)")
                        color: root.focusIdx === 0 ? "#090c12" : shell.fgColor
                        font.pixelSize: 13
                        font.weight: Font.Bold
                    }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            root.focusIdx = 0
                            root._triggerPrimary()
                        }
                    }
                }

                // Secondary Action Button (focusIdx === 1)
                Rectangle {
                    visible: shell.updateChecking || shell.updateError.length > 0 || shell.updateAvailable || shell.updateCanInstall
                    height: 44
                    width: secTxt.implicitWidth + 32
                    radius: 11
                    color: (shell.updateChecking || root.focusIdx === 1) ? "#33ffffff" : shell.glassColor
                    border.width: (shell.updateChecking || root.focusIdx === 1) ? 2 : 1
                    border.color: (shell.updateChecking || root.focusIdx === 1) ? "#ffffff" : shell.glassBorderColor

                    Text {
                        id: secTxt
                        anchors.centerIn: parent
                        text: shell.updateChecking
                              ? "Cancel (B)"
                              : (shell.updateAvailable
                                 ? "Not Now (B)"
                                 : (shell.updateError.length > 0
                                    ? "Close (B)"
                                    : "Reinstall Latest from GitHub"))
                        color: shell.fgColor
                        font.pixelSize: 13
                        font.weight: Font.DemiBold
                    }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            root.focusIdx = 1
                            root._triggerSecondary()
                        }
                    }
                }
            }
        }
    }
}
