import { parentPort, workerData } from 'node:worker_threads';
import { loadContract } from 'licanius';

const plan = loadContract(workerData.artifact);
parentPort.postMessage(plan.validateIpc(workerData.input).errorCount);
