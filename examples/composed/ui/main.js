// Copyright 2026 The oneberth Authors
// SPDX-License-Identifier: Apache-2.0

// The page of the composed backend: it imports both applications.

import { shell } from "./shell.js";
import * as todo from "./todo.js";
import * as notes from "./notes.js";

shell([todo, notes]);
