// Fictional demo data. The final scenario is available via Test call.
const team = ["Unassigned", "Me", "Riya", "Sameer"];
const times = ["2:42 pm", "2:17 pm", "1:36 pm", "1:02 pm", "12:38 pm", "11:25 am", "10:40 am"];
const agents = [
  {
    "name": "Receptionist",
    "icon": "phone",
    "description": "Answer routine questions and capture requests for a visit.",
    "greeting": "Hello, I’m the AI receptionist. How can I help?",
    "enabled": true,
    "scenario": 1
  },
  {
    "name": "Admission counsellor",
    "icon": "school",
    "description": "Capture course interest and a convenient counselling time.",
    "greeting": "Hello, I’m the AI admissions assistant. Which course interests you?",
    "enabled": true,
    "scenario": 0
  },
  {
    "name": "Follow-up caller",
    "icon": "time",
    "description": "Return a specific requested call. Check permission first.",
    "greeting": "Hello, I’m the AI assistant calling about your requested follow-up.",
    "enabled": false,
    "scenario": 7
  }
];
const scenarios = [
  {
    "caller": "Ananya Joshi",
    "agent": 1,
    "topic": "Weekend maths batch",
    "language": "Marathi",
    "duration": "2m 14s",
    "intent": "Callback requested",
    "priority": true,
    "summary": "A parent asked about Class 10 maths tuition and Saturday timings. She would like a counsellor to call after 4 pm.",
    "action": "Confirm Saturday batch availability",
    "due": "Today, 4 pm",
    "excerpt": [
      "माझ्या मुलीसाठी दहावीचा शनिवारचा गणिताचा वर्ग आहे का?",
      "मी तुमची विनंती नोंदवली आहे. प्रवेशाबाबत आमची टीम तुम्हाला कधी फोन करू शकते?",
      "आज चारनंतर फोन करा."
    ]
  },
  {
    "caller": "Nikhil Patil",
    "agent": 0,
    "topic": "Visit to the centre",
    "language": "English",
    "duration": "1m 06s",
    "intent": "Visit requested",
    "priority": true,
    "summary": "Nikhil would like to visit the centre tomorrow morning. No visit has been confirmed.",
    "action": "Check a morning visit with reception",
    "due": "Today, 5 pm",
    "excerpt": [
      "Could I visit the centre tomorrow morning?",
      "I can request a visit. What time works for you?",
      "Around ten. Please confirm first."
    ]
  },
  {
    "caller": "Zoya Shaikh",
    "agent": 1,
    "topic": "Science course fees",
    "language": "Hindi",
    "duration": "1m 48s",
    "intent": "Payment enquiry",
    "priority": true,
    "summary": "A parent asked about the fees for the science course. The agent escalated a question about instalments.",
    "action": "Explain the instalment options",
    "due": "Today, 6 pm",
    "excerpt": [
      "क्या साइंस की फीस किस्तों में भर सकते हैं?",
      "इसकी पुष्टि हमारी टीम करेगी। आपको कब कॉल करें?",
      "आज शाम छह बजे।"
    ]
  },
  {
    "caller": "Akash Desai",
    "agent": 0,
    "topic": "Directions to class",
    "language": "English",
    "duration": "42s",
    "intent": "Directions",
    "priority": false,
    "summary": "Akash asked which entrance to use. The receptionist shared the approved directions.",
    "action": "Directions provided",
    "due": "Answered",
    "excerpt": [
      "Which entrance should I use?",
      "Please use Gate 2, next to the book shop.",
      "Got it, thanks."
    ]
  },
  {
    "caller": "Kavita Singh",
    "agent": 2,
    "topic": "Trial lesson reminder",
    "language": "Hindi",
    "duration": "56s",
    "intent": "Trial confirmed",
    "priority": false,
    "summary": "Kavita requested a reminder and has confirmed she will attend the trial.",
    "action": "Attendance confirmed",
    "due": "Answered",
    "excerpt": [
      "हाँ, मैंने रिमाइंडर के लिए कहा था।",
      "कल की ट्रायल क्लास में आप आ रहे हैं?",
      "हाँ, मैं आऊँगी।"
    ]
  },
  {
    "caller": "Rohan Kale",
    "agent": 0,
    "topic": "Holiday opening hours",
    "language": "Marathi",
    "duration": "1m 25s",
    "intent": "Hours enquiry",
    "priority": false,
    "summary": "Rohan asked about holiday hours. The current schedule does not list holidays.",
    "action": "Check opening hours with the owner",
    "due": "Tomorrow, 10 am",
    "excerpt": [
      "सुट्टीच्या दिवशी वर्ग सुरू असतात का?",
      "मी तुमचा प्रश्न आमच्या टीमला पाठवते.",
      "ठीक आहे, उद्या कळवा."
    ]
  },
  {
    "caller": "Neha Rao",
    "agent": 0,
    "topic": "Reception hours",
    "language": "English",
    "duration": "37s",
    "intent": "Hours enquiry",
    "priority": false,
    "summary": "Neha asked about regular opening hours. The agent shared the weekday schedule.",
    "action": "Opening hours provided",
    "due": "Answered",
    "excerpt": [
      "When does reception open?",
      "At 9 am on weekdays.",
      "Thank you."
    ]
  },
  {
    "caller": "Pratik Jain",
    "agent": 2,
    "topic": "Requested counselling callback",
    "language": "English",
    "duration": "1m 38s",
    "intent": "Reschedule requested",
    "priority": true,
    "summary": "A parent requested a call about rescheduling a counselling session. He prefers Friday after 5 pm.",
    "action": "Find a Friday slot and confirm",
    "due": "Tomorrow, 11 am",
    "excerpt": [
      "I requested a call to move my appointment.",
      "What time would work better?",
      "Friday after five if possible."
    ]
  }
];
