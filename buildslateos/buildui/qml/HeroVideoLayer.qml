import QtQuick
import QtMultimedia

Item {
    id: root
    property bool paused: false

    readonly property string activeKey: shell.activeVideoKey
    readonly property string activeUrl: shell.focusedVideoUrl

    property bool _reportedFailure: false
    property bool _frameReady: false
    property bool _playRequested: false

    opacity: _frameReady && !_reportedFailure ? 1.0 : 0.0
    Behavior on opacity {
        NumberAnimation { duration: 220; easing.type: Easing.OutCubic }
    }

    function _fail(reason) {
        if (_reportedFailure)
            return
        _reportedFailure = true
        _frameReady = false
        _playRequested = false
        stallTimer.stop()
        player.stop()
        shell.reportHeroVideoFailure(root.activeKey, reason)
    }

    function _startSource() {
        _reportedFailure = false
        _frameReady = false
        _playRequested = false
        stallTimer.stop()
        if (activeUrl.length > 0 && !paused) {
            player.stop()
            player.source = activeUrl
            _playRequested = true
            player.play()
            stallTimer.restart()
        } else {
            player.stop()
        }
    }

    onActiveUrlChanged: _startSource()
    onActiveKeyChanged: _startSource()

    onPausedChanged: {
        if (paused) {
            player.pause()
            stallTimer.stop()
        } else if (activeUrl.length > 0 && !_reportedFailure) {
            _playRequested = true
            player.play()
            if (!_frameReady)
                stallTimer.restart()
        }
    }

    Component.onCompleted: _startSource()

    Component.onDestruction: {
        stallTimer.stop()
        player.stop()
    }

    AudioOutput {
        id: silentAudio
        muted: true
        volume: 0.0
    }

    MediaPlayer {
        id: player
        audioOutput: silentAudio
        videoOutput: videoOut
        loops: MediaPlayer.Infinite

        onErrorOccurred: function(error, errorString) {
            var msg = (errorString && errorString.length > 0)
                      ? errorString
                      : ("MediaPlayer error code " + error)
            root._fail(msg)
        }

        onMediaStatusChanged: function(status) {
            if (status === MediaPlayer.InvalidMedia) {
                root._fail("InvalidMedia — unsupported video codec or stream")
            } else if (status === MediaPlayer.NoMedia && root._playRequested && !root._frameReady) {
                root._fail("NoMedia — QtMultimedia could not open video source")
            }
        }

        onPlaybackStateChanged: function(state) {
            if (state === MediaPlayer.StoppedState && root._playRequested && !root._frameReady && !root.paused) {
                // Only treat unexpected stop with error or invalid media as immediate failure;
                // otherwise stallTimer catches silent stops cleanly.
                if (player.error !== MediaPlayer.NoError) {
                    root._fail(player.errorString || ("Playback stopped with error " + player.error))
                }
            }
        }

        // CRITICAL FIX (Phase 1.1): Do NOT mark _frameReady on hasVideoChanged alone!
        // Qt 6 FFmpeg sets hasVideo=true from MP4 headers even when H.264/HEVC decoding fails.
        // Require real playback advancement (position > 150ms) + PlayingState + NoError.
        onPositionChanged: function(pos) {
            if (pos > 150
                && player.playbackState === MediaPlayer.PlayingState
                && player.hasVideo
                && player.error === MediaPlayer.NoError) {
                root._frameReady = true
                stallTimer.stop()
            }
        }
    }

    VideoOutput {
        id: videoOut
        anchors.fill: parent
        fillMode: VideoOutput.PreserveAspectCrop
    }

    // Watchdog for silent codec decode stalls (e.g., H.264/HEVC MP4 on stock Fedora ffmpeg-free)
    Timer {
        id: stallTimer
        interval: 3500
        repeat: false
        onTriggered: {
            if (!root._frameReady && !root.paused && root.activeUrl.length > 0) {
                var extra = player.errorString && player.errorString.length > 0
                            ? (" (" + player.errorString + ")")
                            : (" (state=" + player.playbackState + ", status=" + player.mediaStatus + ", hasVideo=" + player.hasVideo + ")")
                root._fail("Video failed to decode frames within 3.5s" + extra)
            }
        }
    }
}
