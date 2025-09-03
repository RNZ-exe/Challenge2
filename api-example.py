import requests

url = "kit-tracker.peacemosquitto.workers.dev"

payload = {}
headers = {
  'Authorization': 'Bearer <API-TOKEN>'
}

response = requests.request("GET", url, headers=headers, data=payload)

print(response.text)
