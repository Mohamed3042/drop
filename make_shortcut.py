"""Writes the unsigned Shortcut. Sign it on a Mac:
shortcuts sign --mode anyone --input Drop-unsigned.shortcut --output Drop.shortcut"""
import plistlib
import sys
import uuid

PAGE = "https://mohamed3042.github.io/drop/"
ASHELL = {"BundleIdentifier": "AsheKube.app.a-Shell", "Name": "a-Shell", "TeamIdentifier": "VG8Z23C8YL"}
MARK = "\ufffc"


def output(action_id, name):
    return {"Type": "ActionOutput", "OutputUUID": action_id, "OutputName": name}


def text(value, **parts):
    """A text field; {name} in it becomes the output of an earlier action."""
    attachments = {}
    for name, part in parts.items():
        at = value.index("{%s}" % name)
        value = value.replace("{%s}" % name, MARK, 1)
        attachments["{%d, 1}" % at] = part
    return {"WFSerializationType": "WFTextTokenString", "Value": {"string": value, "attachmentsByRange": attachments}}


def workflow(page=PAGE):
    plain, coded = str(uuid.uuid4()).upper(), str(uuid.uuid4()).upper()
    command = "\n".join([
        "mkdir -p ~/Documents/drop",
        "cd ~/Documents/drop",
        # Only a complete fetch replaces the copy from last time, so it still works without this site.
        "dash -c 'curl -fsSL --max-time 30 %sdrop.py -o drop.new && mv -f drop.new drop.py'" % page,
        "dash -c 'curl -fsSL --max-time 30 %sindex.html -o index.new && mv -f index.new index.html'" % page,
        "python3 drop.py b64:{link}",
    ])
    actions = [
        ("is.workflow.actions.gettext", {"UUID": plain, "WFTextActionText": text("{in}", **{"in": {"Type": "ExtensionInput"}})}),
        ("is.workflow.actions.base64encode", {
            "UUID": coded, "WFEncodeMode": "Encode", "WFBase64LineBreakMode": "None",
            "WFInput": {"WFSerializationType": "WFTextTokenAttachment", "Value": output(plain, "Text")}}),
        ("is.workflow.actions.openapp", {"WFAppIdentifier": ASHELL["BundleIdentifier"], "WFSelectedApp": ASHELL}),
        ("is.workflow.actions.delay", {"WFDelayTime": 1}),
        ("AsheKube.app.a-Shell.ExecuteCommandIntent", {
            "command": text(command, link=output(coded, "Base64 Encoded")),
            "openWindow": "open", "keepGoing": False, "ShowWhenRun": False}),
    ]
    return {
        "WFWorkflowClientVersion": "2607.0.5", "WFWorkflowMinimumClientVersion": 900,
        "WFWorkflowMinimumClientVersionString": "900",
        "WFWorkflowIcon": {"WFWorkflowIconStartColor": 255, "WFWorkflowIconGlyphNumber": 59511},
        "WFWorkflowTypes": ["ActionExtension"], "WFWorkflowHasShortcutInputVariables": True,
        "WFWorkflowInputContentItemClasses": ["WFURLContentItem", "WFStringContentItem"],
        "WFWorkflowNoInputBehavior": {"Name": "WFWorkflowNoInputBehaviorGetClipboard", "Parameters": {}},
        "WFWorkflowOutputContentItemClasses": [], "WFWorkflowImportQuestions": [], "WFQuickActionSurfaces": [],
        "WFWorkflowActions": [{"WFWorkflowActionIdentifier": name, "WFWorkflowActionParameters": values} for name, values in actions],
    }


if __name__ == "__main__":
    with open(sys.argv[1] if len(sys.argv) > 1 else "Drop-unsigned.shortcut", "wb") as out:
        plistlib.dump(workflow(), out, fmt=plistlib.FMT_BINARY)
