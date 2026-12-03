import { Buffer } from "node:buffer";
import { createRequire } from "node:module";
import { types } from "node:util";
import { Table, tableToIPC } from "apache-arrow";

const require = createRequire(import.meta.url);
const supportedOptions = new Set(["maxErrors", "memoryBudget", "workers"]);

function requireSupportedOptions(options) {
  if (options === undefined) return;
  if (options === null || typeof options !== "object" || Array.isArray(options)
      || Reflect.ownKeys(options).some(key => !supportedOptions.has(key))) {
    throw new TypeError("supported prototype options are maxErrors, memoryBudget, and workers");
  }
}

function bufferView(bytes) {
  const backing = types.isUint8Array(bytes) && bytes.buffer;
  if (!types.isArrayBuffer(backing) || backing.resizable) {
    throw new TypeError("expected IPC bytes backed by a fixed, unshared ArrayBuffer");
  }
  return Buffer.from(backing, bytes.byteOffset, bytes.byteLength);
}

export function loadPrototype(addonPath) {
  const native = require(addonPath);
  return {
    compile(fields) {
      const validator = new native.Validator(fields);
      return {
        prepareIpc(bytes) {
          return native.prepareIpc(bufferView(bytes));
        },
        validatePrepared(prepared, options) {
          requireSupportedOptions(options);
          return validator.validatePrepared(prepared, options);
        },
        validateIpc(bytes, options) {
          requireSupportedOptions(options);
          const report = validator.validateIpc(bufferView(bytes), options);
          report.ipcBytesCopied = bytes.byteLength;
          return report;
        },
        validateTable(table, options) {
          if (!(table instanceof Table)) throw new TypeError("expected an Apache Arrow Table");
          requireSupportedOptions(options);
          validator.checkBudget(options);
          const bytes = tableToIPC(table, "stream");
          const report = validator.validateIpc(bufferView(bytes), options);
          report.ipcBytesCopied = bytes.byteLength;
          report.ipcBytesEncoded = bytes.byteLength;
          return report;
        },
      };
    },
  };
}
