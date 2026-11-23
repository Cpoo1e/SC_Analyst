"use strict";

const {contextBridge, ipcRenderer} = require("electron");

contextBridge.exposeInMainWorld("scAnalyst", {
  chooseInput: kind => ipcRenderer.invoke("choose-input", kind),
  getItem: key => ipcRenderer.sendSync("preference", key),
  setItem: (key, value) => ipcRenderer.sendSync("preference", key, value),
});
