import fs from 'node:fs';
import {pathToFileURL} from 'node:url';
const {editDraft, normalizedDraft, roomPlan, editableRoom, supportsDraftWrite, lightAddition} = await import(pathToFileURL(process.argv[2]));
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const original = JSON.stringify(input.document);
let document = input.document;
const errors = [];
for (const operation of input.operations || []) {
  try { document = editDraft(document, operation, input.capabilities); }
  catch (error) { errors.push(error.code || error.message); }
}
console.log(JSON.stringify({document:normalizedDraft(document), errors,
  writable:supportsDraftWrite(document, input.capabilities),
  unchanged:JSON.stringify(input.document) === original,
  additions:document.rooms.map(room => lightAddition(document, room, input.capabilities)),
  editable:document.rooms.map(room => editableRoom(room, input.capabilities)),
  plans:document.rooms.map(room => roomPlan(document, room, input.capabilities))}));
