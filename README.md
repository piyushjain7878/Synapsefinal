# Synapse – AI-Powered Learning Companion

## Overview

Synapse is an AI-powered learning companion designed to help learners study more effectively through personalized AI assistance, progress tracking, and learning analytics.

The platform combines conversational AI with learning management features, allowing users to ask questions, track their progress, review previous interactions, and stay organized throughout their learning journey.

Built as a full-stack application using FastAPI and modern web technologies, Synapse focuses on transforming learning from a collection of disconnected resources into a structured and trackable experience.

---

## Problem Statement

Students often learn using multiple platforms such as YouTube, documentation, blogs, and AI assistants. As a result, they frequently:

* Lose track of what they have already studied
* Forget previous questions and explanations
* Have difficulty measuring learning progress
* Lack a centralized learning companion

Synapse addresses these challenges by combining AI-powered tutoring with progress tracking and learning history management.

---

## Features

### AI Learning Assistant

* Ask technical and academic questions
* Receive AI-generated explanations and guidance
* Interactive conversational learning experience

### Progress Tracking

* Monitor learning activity
* Track completed topics
* Visualize learning progress

### Chat History

* Store previous conversations
* Review earlier questions and responses
* Maintain continuity across learning sessions

### Dashboard Analytics

* Learning statistics
* Progress overview
* Activity insights

### Responsive Interface

* Clean and intuitive user experience
* Mobile-friendly design
* Modern dashboard layout

---

## Tech Stack

### Backend

* FastAPI
* Python

### Frontend

* HTML
* CSS
* JavaScript

### AI Integration

* Groq API

### Data Storage

* JSON-based persistence

---

## Architecture

```text
User
  │
  ▼
Frontend (HTML/CSS/JavaScript)
  │
  ▼
FastAPI Backend
  │
  ├── AI Service (Groq API)
  │
  ├── Chat History Manager
  │
  └── Progress Tracking Engine
  │
  ▼
JSON Data Storage
```

## Project Structure

```text
Synapse/
│
├── Static/
│   ├── css/
│   ├── js/
│   ├── assets/
│   └── pages/
│
├── main.py
├── requirements.txt
├── chat_history.json
├── progress_db.json
├── .env.example
├── .gitignore
└── README.md
```

---

## Installation

### Clone Repository

```bash
git clone https://github.com/piyushjain7878/synapse-ai-learning-companion.git
cd synapse-ai-learning-companion
```

### Create Virtual Environment

```bash
python -m venv venv
```

### Activate Virtual Environment

Mac/Linux:

```bash
source venv/bin/activate
```

Windows:

```bash
venv\Scripts\activate
```

### Install Dependencies

```bash
pip install -r requirements.txt
```

### Configure Environment Variables

Create a `.env` file using `.env.example` as reference.

Example:

```env
GROQ_API_KEY=your_api_key_here
```

### Run Application

```bash
python main.py
```

Application will be available locally.

---

## API Endpoints

### Chat

```http
POST /chat
```

Generate AI responses based on user queries.

### Progress

```http
GET /progress
```

Retrieve learning progress information.

### History

```http
GET /history
```

Retrieve previous conversations.

---

## Screenshots

Add screenshots of:

* Dashboard
* AI Chat Interface
* Progress Tracking Page
* Chat History Page

---

## Future Improvements

* User Authentication
* Database Migration (SQLite/PostgreSQL)
* Personalized Learning Roadmaps
* Advanced Analytics Dashboard
* Topic Recommendations
* Learning Streak Tracking
* Cloud Deployment

---

## Key Learnings

This project provided hands-on experience with:

* Full-stack web development
* FastAPI backend development
* REST API design
* AI service integration
* Data persistence
* Frontend-backend communication
* Product-focused development

---

## Author

**Piyush Jain**

B.Tech Student | Java Full Stack & Software Development Enthusiast

LinkedIn: www.linkedin.com/in/piyush-jain-4603042a3

GitHub: https://github.com/piyushjain7878
