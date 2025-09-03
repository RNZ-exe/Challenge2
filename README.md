# Challenge 2. OpTech Kit Tracker

## Outline

There are dozens of sensors, cameras, beacons and other pieces
of Operational Technology (OpTech) deployed in theatres around the world and this
is only increasing. 

There is no single place where the OpTech lead can maintain
oversight of this deployed equipment. You are required to create a software solution
to this problem. 

## User Requirements

The OpTech lead has the following user requirements for the
solution:

  - Must allow the user to easily create, read, update and delete equipment
  entries (ideally using a GUI)
  - Must include all of the equipment data in the provided kit spreadsheet.
  - Must pull device data from the provided API to get updates with relevant
  sensor information such as:
    - Current GPS location
    - Battery status
    - Most recent image captured
  - Should have the entries overlayed on an interactive map which updates as
  new requests hit the API
  - Should update the database of equipment as requests hit the API.
  - Should allow user to interact with the equipment entry through the GUI.
  - Should actively monitor the status of networked OpTech (using pings, routine
  API calls etc) and provide an appropriate alert when connectivity is lost.
  - Should provide a more urgent notification when the tamper status changes.
  - Could allow easy viewing of live feeds (embedded) within your solution from
  cameras which are currently streaming.

## Additional detail:

API URL (Requires Bearer token): https://kit-tracker.peacemosquitto.workers.dev/ 

curl --location 'kit-tracker.peacemosquitto.workers.dev' \
--header 'Authorization: Bearer 63T-nAch05-p3W5-lIn60t'

In this repo you'll find sample data

- If you are ready for viewing of a live feed within your solution, we have a live feed
camera streaming RTSP on the WiFi network which you can use and this will
simulate a device feed, just ask when you are ready.
