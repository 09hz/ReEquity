// Leave-site confirmation, armed only while a background job is running.
//
// The server decides whether a job is active (services/jobs/leave_guard.py)
// and writes the answer to the #leave-guard-armed store; a clientside callback
// passes it to setArmed below. Browsers show their own wording in this dialog
// and ignore any text supplied here -- the handler only decides whether the
// dialog appears at all.
(function () {
    var armed = false;

    window.dash_clientside = window.dash_clientside || {};
    window.dash_clientside.leave_guard = {
        setArmed: function (isArmed) {
            armed = isArmed === true;
        },
    };

    window.addEventListener("beforeunload", function (event) {
        if (!armed) {
            return undefined;
        }
        event.preventDefault();
        // Older Chromium and Safari need returnValue set to show the dialog.
        event.returnValue = "";
        return "";
    });
})();
