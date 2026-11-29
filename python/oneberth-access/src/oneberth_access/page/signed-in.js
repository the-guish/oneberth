// Copyright 2026 The oneberth Authors
// SPDX-License-Identifier: Apache-2.0

// The script of /auth/signed-in: the new window of a sign-in tells the frame
// that the sign-in ended, and closes. A browser may refuse to close it, and the
// page then says the person may close it.

const channel = new BroadcastChannel("oneberth-access");
channel.postMessage("signed-in");
channel.close();
window.close();
