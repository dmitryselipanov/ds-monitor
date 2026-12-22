// DS Track Bridge: a Cubase MIDI Remote script that tells DS Monitor which track is selected, so
// Find a Sound can open with it. It only reads the name; it controls nothing in Cubase.
//
// Installed as ~/Documents/Steinberg/Cubase/MIDI Remote/Driver Scripts/Local/DSScoring/TrackBridge/
// DSScoring_TrackBridge.js. Needs an IAC Driver bus named "DS Bridge" (Audio MIDI Setup).

var midiremote_api = require('midiremote_api_v1');
var driver = midiremote_api.makeDeviceDriver('DSScoring', 'TrackBridge', 'Dmitry Selipanov');

var PORT = 'IAC Driver DS Bridge';
var midiInput = driver.mPorts.makeMidiInput('DS Bridge In');
var midiOutput = driver.mPorts.makeMidiOutput('DS Bridge Out');

// Both names in full: an earlier version only checked how the output's name ended, and got in the
// way of MetaGrid's scripts.
driver.makeDetectionUnit().detectPortPair(midiInput, midiOutput)
    .expectInputNameEquals(PORT)
    .expectOutputNameEquals(PORT);

// A script needs a surface with at least one element; nothing is sent to it or bound.
driver.mSurface.makeKnob(0, 0, 1, 1);

var page = driver.mMapping.makePage('DS Bridge');

page.mHostAccess.mTrackSelection.mMixerChannel.mOnTitleChange = function (activeDevice, activeMapping, name) {
    if (name) sendName(activeDevice, String(name));
};

// F0 7D "track:" + the name, percent-encoded F7. SysEx carries 7-bit bytes only; encoded, Cyrillic
// and accented names get through too.
function sendName(activeDevice, name) {
    var text;
    try {
        text = 'track:' + encodeURIComponent(name.slice(0, 120));
    } catch (e) {
        return; // a name cut in the middle of an emoji
    }
    var bytes = [0xF0, 0x7D];
    for (var i = 0; i < text.length; i++) bytes.push(text.charCodeAt(i));
    bytes.push(0xF7);
    midiOutput.sendMidi(activeDevice, bytes);
}
