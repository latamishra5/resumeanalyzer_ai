import json
import logging
import math
import os
import re
import tempfile

from dotenv import load_dotenv
from google import genai
import pypdf
import requests

from backend.config.settings import ENV_PATH

logger = logging.getLogger(__name__)


def clean_markdown(text):
    """Strip common markdown syntax for plain text or PDF rendering."""
    if not text:
        return ""

    text = re.sub(r'\*\*(.*?)\*\*', r'\1', text)
    text = re.sub(r'\*(.*?)\*', r'\1', text)
    text = re.sub(r'__(.*?)__', r'\1', text)
    text = re.sub(r'_(.*?)_', r'\1', text)
    text = re.sub(r'^#{1,6}\s+', '', text, flags=re.MULTILINE)
    text = re.sub(r'\[(.*?)\]\(.*?\)', r'\1', text)
    return text.strip()


class AIResumeAnalyzer:
    def __init__(self, notifier=None):
        # Load environment variables
        load_dotenv(ENV_PATH)
        load_dotenv()

        self.notifier = notifier

        # Configure Google Gemini AI
        self.google_api_key = os.getenv("GOOGLE_API_KEY")
        self.openrouter_api_key = os.getenv("OPENROUTER_API_KEY")

        self.gemini_client = (
            genai.Client(api_key=self.google_api_key)
            if self.google_api_key and self.google_api_key not in {
                "your_google_api_key_here",
                "your_google_gemini_api_key_here",
            }
            else None
        )

    def _notify(self, level, message):
        """Emit status or error messages without coupling backend to any UI framework."""
        if self.notifier is not None:
            self.notifier(level, message)
        elif level == "error":
            logger.error(message)
        elif level == "warning":
            logger.warning(message)
        else:
            logger.info(message)
    
    def extract_text_from_pdf(self, pdf_file):
        """Extract text from PDF using pypdf"""
        text = ""
        
        # Save the uploaded file to a temporary file
        with tempfile.NamedTemporaryFile(delete=False, suffix='.pdf') as temp_file:
            if hasattr(pdf_file, 'getbuffer'):
                temp_file.write(pdf_file.getbuffer())
            elif hasattr(pdf_file, 'read'):
                temp_file.write(pdf_file.read())
                pdf_file.seek(0)  # Reset file pointer
            else:
                # If it's already bytes
                temp_file.write(pdf_file)
            temp_path = temp_file.name
        
        try:
            # Extract text using pypdf
            with open(temp_path, 'rb') as file:
                pdf_reader = pypdf.PdfReader(file)
                for page in pdf_reader.pages:
                    page_text = page.extract_text()
                    if page_text:
                        text += page_text + "\n"
            
            os.unlink(temp_path)  # Clean up the temp file
            return text.strip()
            
        except Exception as e:
            # Clean up temp file even if extraction fails
            try:
                os.unlink(temp_path)
            except:
                pass
            
            self._notify("error", f"PDF text extraction failed: {str(e)}")
            self._notify("info", "Your PDF might be image-based or scanned. Try uploading a text-based PDF.")
            return ""
    
    def extract_text_from_docx(self, docx_file):
        """Extract text from DOCX file"""
        from docx import Document
        
        # Save the uploaded file to a temporary file
        with tempfile.NamedTemporaryFile(delete=False, suffix='.docx') as temp_file:
            temp_file.write(docx_file.getbuffer())
            temp_path = temp_file.name
        
        text = ""
        try:
            doc = Document(temp_path)
            for para in doc.paragraphs:
                text += para.text + "\n"
        except Exception as e:
            self._notify("error", f"Error extracting text from DOCX: {e}")
        
        os.unlink(temp_path)  # Clean up the temp file
        return text
    
    def analyze_resume_with_gemini(self, resume_text, job_description=None, job_role=None):
        """Analyze resume using Google Gemini AI"""
        if not resume_text:
            return {"error": "Resume text is required for analysis."}
        
        if not self.gemini_client:
            return self._fallback_analysis(resume_text, job_description, job_role)

        try:
            base_prompt = f"""
            You are a resume expert. Analyze this resume and give simple, clear advice that anyone can understand.
            
            IMPORTANT: Use simple language. Be direct and practical. Give specific examples.
            
            Format your response like this:
            
            ## Overall Assessment
            [Write 2-3 sentences about the resume quality in simple terms. Is it good, average, or needs work?]
            
            ## What's Good
            [List 3-5 things that are good about this resume. Use simple bullet points.]
            
            ## What Needs Improvement
            [List 3-5 specific things to fix. Be very clear and simple. Examples: "Add your phone number", "Use bullet points for experience", "Remove old jobs from 10 years ago"]
            
            ## Skills Section
            **Skills Found**: [List the skills you see in the resume]
            **Skills to Add**: [List 3-5 specific skills that would help. Keep it simple. Examples: "Microsoft Excel", "Customer Service", "Project Management"]
            **Why These Skills Matter**: [Explain in 1-2 sentences why these skills are useful]
            
            ## Experience Section
            [Check the experience section and give simple advice. Examples: "Add numbers to show your results (like 'managed 5 people' or 'increased sales by 20%')", "Start each point with action words like 'Managed', 'Created', 'Improved'"]
            
            ## Education Section
            [Check the education section and give simple advice. Examples: "Add your degree and school name", "Include graduation year", "Add GPA if it's good (above 3.0)", "List relevant courses"]
            
            ## Formatting Tips
            [Give simple formatting advice. Examples: "Use bullet points instead of paragraphs", "Keep font size between 10-12 points", "Use bold for section headers", "Save as PDF file"]
            
            ## ATS Score
            [Give ATS score from 0-100 and simple advice. Examples: "ATS Score: 75/100. Your resume will pass most automated scans. Add these keywords to improve: 'project management', 'customer service', 'data analysis'"]
            
            ## Suggested Courses
            [List 2-3 simple course suggestions. Examples: "Take a Microsoft Excel course", "Learn project management basics", "Get a certification in your field"]
            
            ## Resume Score
            [Give score from 0-100 with simple explanation. Examples: "Resume Score: 72/100. Good resume but needs some improvements to be excellent."]
            
            NOTE: Be realistic with scores. Most resumes should score between 60-85. Only give 90+ for truly exceptional resumes.
            
            Resume:
            {resume_text}
            """
            
            if job_role:
                base_prompt += f"""
                
                The candidate is targeting a role as: {job_role}
                
                ## Role Alignment Analysis
                [Analyze how well the resume aligns with the target role of {job_role}. Provide specific recommendations to better align the resume with this role.]
                """
            
            if job_description:
                base_prompt += f"""
                
                Additionally, compare this resume to the following job description:
                
                Job Description:
                {job_description}
                
                ## Job Match Analysis
                [Provide a detailed analysis of how well the resume matches the job description, with a match percentage and specific areas of alignment and misalignment]
                
                ## Key Job Requirements Not Met
                [List specific requirements from the job description that are not addressed in the resume, with recommendations on how to address each gap]
                """
            
            model_names = [
                "gemini-2.5-flash",
                "gemini-2.0-flash",
                "gemini-2.0-flash-lite",
                "gemini-1.5-flash",
            ]
            response = None
            selected_model = None
            for model_name in model_names:
                try:
                    candidate_response = self.gemini_client.models.generate_content(
                        model=model_name,
                        contents=base_prompt,
                    )
                    if candidate_response and getattr(candidate_response, "text", None):
                        response = candidate_response
                        selected_model = model_name
                        break
                except Exception as exc:
                    logger.debug("Gemini model %s unavailable: %s", model_name, exc)
                    continue

            if not response or not getattr(response, "text", None):
                return self._fallback_analysis(resume_text, job_description, job_role)

            analysis = response.text.strip()

            # Extract resume score if present
            resume_score = self._extract_score_from_text(analysis)

            # Extract ATS score if present
            ats_score = self._extract_ats_score_from_text(analysis)
            structured = self.build_structured_insights(
                resume_text,
                job_description=job_description,
                job_role=job_role,
            )

            result = {
                "analysis": analysis,
                "resume_score": resume_score,
                "ats_score": ats_score,
                "analysis_mode": "gemini_ai",
                "model_id": selected_model,
                "structured": structured,
            }
            if job_description:
                result["job_match_score"] = structured.get("keyword_match_score", ats_score)
            return result
        
        except Exception as e:
            return self._fallback_analysis(resume_text, job_description, job_role)

    def _fallback_analysis(self, resume_text, job_description=None, job_role=None):
        """Fallback analysis when AI API is not available"""
        try:
            # Basic text analysis
            text_length = len(resume_text)
            word_count = len(resume_text.split())
            
            # Extract basic information
            lines = resume_text.split('\n')
            has_email = any('@' in line for line in lines)
            has_phone = any(char.isdigit() and len(line) > 10 for line in lines for char in line)
            
            # Check for common sections
            has_experience = any(keyword.lower() in resume_text.lower() for keyword in ['experience', 'work', 'employment'])
            has_education = any(keyword.lower() in resume_text.lower() for keyword in ['education', 'university', 'college'])
            has_skills = any(keyword.lower() in resume_text.lower() for keyword in ['skills', 'technical', 'technologies'])
            
            # Generate deterministic heuristic scores based on detected resume signals
            resume_score = 45
            ats_score = 50

            if has_email and has_phone:
                resume_score += 8
                ats_score += 10
            if has_experience:
                resume_score += 12
                ats_score += 12
            if has_education:
                resume_score += 8
                ats_score += 8
            if has_skills:
                resume_score += 7
                ats_score += 10
            if 300 <= word_count <= 900:
                resume_score += 5
                ats_score += 5

            # Cap scores at 85 for fallback heuristic analysis
            resume_score = min(max(resume_score, 30), 85)
            ats_score = min(max(ats_score, 35), 90)
            
            # Generate specific skill suggestions based on common roles
            missing_skills_suggestions = []
            if job_role and job_role.lower():
                role_lower = job_role.lower()
                if any(keyword in role_lower for keyword in ['software', 'developer', 'engineer', 'programmer']):
                    missing_skills_suggestions = [
                        "Git/GitHub - Essential for version control",
                        "Docker/Kubernetes - Required for modern deployment",
                        "REST API Development - Fundamental for backend roles",
                        "CI/CD Pipelines - Standard in software development",
                        "Cloud Platforms (AWS/Azure/GCP) - Required for most tech roles"
                    ]
                elif any(keyword in role_lower for keyword in ['data', 'analyst', 'science']):
                    missing_skills_suggestions = [
                        "Python with Pandas/NumPy - Essential for data analysis",
                        "SQL - Critical for database operations",
                        "Tableau/Power BI - Required for data visualization",
                        "Machine Learning basics - Important for advanced analytics",
                        "Statistical Analysis - Fundamental for data roles"
                    ]
                elif any(keyword in role_lower for keyword in ['manager', 'lead', 'project']):
                    missing_skills_suggestions = [
                        "Agile/Scrum methodologies - Standard in project management",
                        "PMP Certification - Valuable for leadership roles",
                        "Stakeholder Management - Critical for managers",
                        "Budget Management - Important for project leads",
                        "Risk Assessment - Essential for project success"
                    ]
                else:
                    missing_skills_suggestions = [
                        "Microsoft Office Suite - Essential for most roles",
                        "Communication Skills - Critical for professional success",
                        "Time Management - Important for productivity",
                        "Team Collaboration - Required in most workplaces",
                        "Problem-Solving Skills - Valuable across all roles"
                    ]
            else:
                missing_skills_suggestions = [
                    "Digital Literacy - Essential in modern workplace",
                    "Communication Skills - Critical for professional success",
                    "Industry-specific tools - Depends on your field",
                    "Project Management - Valuable across roles",
                    "Data Analysis - Increasingly important skill"
                ]

            analysis = f"""
## Overall Assessment
This resume has been analyzed using our basic analysis system. The resume shows {word_count} words and {text_length} characters. {'The length is appropriate for a professional resume.' if 300 <= word_count <= 600 else 'Consider adjusting length - ideal resumes are 300-600 words.'}

## Professional Profile Analysis
The resume contains standard sections that are typically expected in professional resumes. {'Contact information is present.' if has_email and has_phone else 'Contact information may be incomplete - add email and phone number.'}

## Skills Analysis
- **Current Skills**: Skills section {'detected' if has_skills else 'not clearly identified - add a dedicated skills section'}
- **Skill Proficiency**: Cannot be fully assessed without detailed AI analysis
- **Missing Critical Skills**: 
{chr(10).join([f"  • {skill}" for skill in missing_skills_suggestions[:5]])}
- **Recommended Certifications**: 
  • Google Professional Certification (relevant to your field)
  • Industry-specific certification
  • Project Management certification (if applicable)

## Experience Analysis
Work experience section {'found' if has_experience else 'not clearly identified - add professional experience section'}. Consider:
- Adding quantifiable achievements (e.g., "Increased efficiency by 25%")
- Using strong action verbs (Led, Developed, Implemented, Optimized)
- Including specific technologies and tools used
- Highlighting project outcomes and business impact

## Education Analysis
Education section {'found' if has_education else 'not clearly identified - add education section'}. Ensure you include:
- Degree name and major
- University/college name
- Graduation date
- GPA (if above 3.0)
- Relevant coursework or academic projects

## Key Strengths
- {'Contact information included' if has_email and has_phone else 'Add contact information'}
- {'Experience section present' if has_experience else 'Add work experience section'}
- {'Education section present' if has_education else 'Add education section'}
- {'Skills section present' if has_skills else 'Add skills section'}
- Resume structure follows standard format

## Areas for Improvement
- Add a professional summary at the top (2-3 sentences highlighting key achievements)
- Include specific metrics and numbers in experience descriptions
- Add links to LinkedIn, GitHub, or portfolio website
- Tailor skills to match your target job requirements
- Include relevant keywords for ATS optimization
- Remove any irrelevant experience that doesn't support your career goals
- Add a dedicated technical skills section with proficiency levels

## ATS Optimization Assessment
ATS Score: {ats_score}/100
**Specific Recommendations:**
- Use standard section headings: "Professional Experience", "Education", "Skills", "Projects"
- Include keywords from your target job descriptions
- Avoid tables, columns, and complex formatting
- Use standard fonts (Arial, Calibri, Times New Roman)
- Remove graphics, images, and fancy formatting
- Save as .docx or PDF (not image-based)
- Include both acronyms and full terms (e.g., "Customer Relationship Management (CRM)")

## Recommended Courses/Certifications
{chr(10).join([f"  • {cert}" for cert in missing_skills_suggestions[:3]])}

## Resume Score
Resume Score: {resume_score}/100

*Note: For detailed AI-powered analysis with personalized recommendations, ensure your Google API key is properly configured in the .env file.*
"""
            structured = self.build_structured_insights(
                resume_text,
                job_description=job_description,
                job_role=job_role,
            )
            result = {
                "analysis": analysis,
                "resume_score": resume_score,
                "ats_score": ats_score,
                "fallback_used": True,
                "analysis_mode": "deterministic_fallback",
                "structured": structured,
            }
            if job_description:
                result["job_match_score"] = structured.get("keyword_match_score", ats_score)
            return result
            
        except Exception as e:
            return {"error": f"Fallback analysis failed: {str(e)}"}

    _ROLE_KEYWORDS = {
        "software": ["python", "java", "javascript", "typescript", "sql", "git", "docker", "kubernetes", "rest api", "ci/cd", "aws", "testing"],
        "data": ["python", "sql", "pandas", "numpy", "machine learning", "statistics", "tableau", "power bi", "etl", "scikit-learn", "aws"],
        "product": ["roadmap", "agile", "scrum", "stakeholder", "kpi", "a/b testing", "user research", "sql", "analytics", "prioritization"],
        "design": ["figma", "wireframing", "prototyping", "user research", "design system", "accessibility", "usability testing", "html", "css"],
        "manager": ["agile", "scrum", "budgeting", "risk management", "stakeholder", "kpi", "mentoring", "strategy", "cross-functional"],
        "default": ["communication", "project management", "problem solving", "data analysis", "git", "sql", "excel", "agile"],
    }

    _WEAK_VERB_MAP = {
        "worked on": "Engineered",
        "helped with": "Collaborated to deliver",
        "responsible for": "Owned and executed",
        "assisted in": "Supported and accelerated",
        "made": "Built and launched",
        "did": "Executed",
        "handled": "Managed and streamlined",
        "participated in": "Contributed to",
    }

    def _select_target_keywords(self, job_description=None, job_role=None, role_info=None):
        """Build a deduplicated list of relevant target keywords from JD or role."""
        keywords = []
        if role_info and isinstance(role_info, dict):
            keywords.extend(str(s).strip() for s in role_info.get("required_skills", []) if str(s).strip())
            keywords.extend(str(s).strip() for s in role_info.get("recommended_skills", []) if str(s).strip())

        if job_description:
            jd_lower = job_description.lower()
            known_terms = sorted(
                {
                    "python", "java", "javascript", "typescript", "c++", "go", "rust", "sql",
                    "postgresql", "mysql", "mongodb", "redis", "docker", "kubernetes", "aws",
                    "azure", "gcp", "terraform", "ci/cd", "git", "github", "fastapi", "django",
                    "flask", "react", "node.js", "next.js", "pandas", "numpy", "scikit-learn",
                    "pytorch", "tensorflow", "tableau", "power bi", "spark", "airflow", "etl",
                    "rest api", "graphql", "microservices", "agile", "scrum", "figma",
                    "unit testing", "pytest", "linux", "llm", "rag", "gemini",
                },
                key=len,
                reverse=True,
            )
            for term in known_terms:
                if re.search(rf"(?<!\w){re.escape(term)}(?!\w)", jd_lower):
                    keywords.append(term.title() if len(term) > 3 else term.upper())

            # Extract high-signal capitalized/technical phrases if curated list matched sparsely
            if len(keywords) < 6:
                stopwords = {
                    "about", "above", "across", "after", "build", "candidate", "company", "create",
                    "daily", "duties", "ensure", "experience", "great", "including", "looking",
                    "other", "position", "qualifications", "required", "requirements", "responsibilities",
                    "role", "skills", "strong", "team", "their", "these", "this", "using", "with",
                    "work", "working", "years", "your",
                }
                tokens = re.findall(r"\b[a-zA-Z][a-zA-Z0-9+#.-]{2,}\b", job_description)
                seen_tokens = set()
                for tok in tokens:
                    low = tok.lower()
                    if low not in stopwords and low not in seen_tokens:
                        seen_tokens.add(low)
                        keywords.append(tok)
                    if len(keywords) >= 14:
                        break

        if len(keywords) < 6:
            role_lower = str(job_role or "").lower()
            bucket = "default"
            if any(k in role_lower for k in ("software", "developer", "engineer", "backend", "frontend", "full stack")):
                bucket = "software"
            elif any(k in role_lower for k in ("data", "analyst", "scientist", "ml", "ai")):
                bucket = "data"
            elif any(k in role_lower for k in ("product", "pm")):
                bucket = "product"
            elif any(k in role_lower for k in ("design", "ux", "ui")):
                bucket = "design"
            elif any(k in role_lower for k in ("manager", "lead", "director")):
                bucket = "manager"
            keywords.extend(self._ROLE_KEYWORDS[bucket])

        deduped = []
        seen = set()
        for kw in keywords:
            norm = kw.strip().lower()
            if norm and norm not in seen:
                seen.add(norm)
                deduped.append(kw.strip())
        return deduped[:16]

    def build_structured_insights(self, resume_text, job_description=None, job_role=None, role_info=None):
        """Compute deterministic structured ATS gap matrix, section scores, and bullet rewrites."""
        text = resume_text or ""
        text_lower = text.lower()
        target_keywords = self._select_target_keywords(job_description, job_role, role_info)

        matched = []
        missing = []
        for kw in target_keywords:
            if re.search(rf"(?<!\w){re.escape(kw.lower())}(?!\w)", text_lower):
                matched.append(kw)
            else:
                missing.append(kw)

        keyword_score = round((len(matched) / len(target_keywords)) * 100) if target_keywords else 0

        has_email = bool(re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", text))
        has_phone = bool(re.search(r"\+?\d[\d\s().-]{7,}\d", text))
        has_links = any(k in text_lower for k in ("linkedin.com", "github.com", "http://", "https://"))
        contact_score = (40 if has_email else 0) + (35 if has_phone else 0) + (25 if has_links else 0)

        has_summary = any(k in text_lower for k in ("summary", "objective", "profile"))
        summary_score = 80 if has_summary else 35

        has_exp = any(k in text_lower for k in ("experience", "employment", "work history"))
        metrics_hits = len(re.findall(r"\b\d+(?:%|\+|k|m|x|\s*years?)\b", text_lower))
        exp_score = (45 if has_exp else 15) + min(metrics_hits * 15, 55)

        has_skills = any(k in text_lower for k in ("skills", "technologies", "tech stack"))
        skills_score = (40 if has_skills else 15) + min(len(matched) * 10, 60)

        has_edu = any(k in text_lower for k in ("education", "university", "bachelor", "master", "degree"))
        edu_score = 90 if has_edu else 30

        bullet_candidates = [
            line.strip().lstrip("-*• ").strip()
            for line in text.splitlines()
            if line.strip() and (
                line.strip().startswith(("-", "*", "•"))
                or any(line.lower().strip().startswith(w) for w in self._WEAK_VERB_MAP)
            )
            and 20 <= len(line.strip()) <= 240
        ][:3]
        bullet_rewrites = self.rewrite_resume_bullets(
            "\n".join(bullet_candidates),
            job_role=job_role,
            job_description=job_description,
            allow_llm=False,
        ) if bullet_candidates else []

        return {
            "matched_keywords": matched,
            "missing_keywords": missing,
            "keyword_match_score": int(keyword_score),
            "section_scores": {
                "Contact & Links": min(100, contact_score),
                "Summary": min(100, summary_score),
                "Experience & Impact": min(100, exp_score),
                "Skills Coverage": min(100, skills_score),
                "Education": min(100, edu_score),
            },
            "bullet_rewrites": bullet_rewrites,
        }

    def rewrite_resume_bullets(self, bullets_text, job_role=None, job_description=None, allow_llm=True):
        """Rewrite resume bullet points into action-and-impact STAR phrasing (Gemini + deterministic fallback)."""
        raw_lines = [
            line.strip().lstrip("-*• ").strip()
            for line in (bullets_text or "").splitlines()
            if line.strip()
        ]
        if not raw_lines:
            return []

        if allow_llm and self.gemini_client:
            prompt = (
                "Rewrite each resume bullet point below to use strong action verbs, clear ownership, "
                "and concise impact metrics placeholders only where numbers aren't already given. "
                f"Target Role: {job_role or 'General Professional'}.\n"
                f"{f'Job Description context: {job_description[:1200]}' if job_description else ''}\n\n"
                "Return ONLY valid JSON: an array of objects with keys 'original', 'improved', and 'reason'.\n"
                "Bullets:\n" + "\n".join(f"- {b}" for b in raw_lines[:6])
            )
            for model_name in ("gemini-2.5-flash", "gemini-2.0-flash", "gemini-2.0-flash-lite"):
                try:
                    resp = self.gemini_client.models.generate_content(
                        model=model_name,
                        contents=prompt,
                        config={"response_mime_type": "application/json"},
                    )
                    payload = json.loads(getattr(resp, "text", "") or "[]")
                    if isinstance(payload, list) and payload:
                        cleaned = []
                        for item in payload:
                            if isinstance(item, dict) and item.get("improved"):
                                cleaned.append({
                                    "original": str(item.get("original", "")).strip(),
                                    "improved": str(item.get("improved", "")).strip(),
                                    "reason": str(item.get("reason", "Strengthened action verb and measurable outcome")).strip(),
                                })
                        if cleaned:
                            return cleaned
                except Exception as exc:
                    logger.debug("Gemini bullet rewriter fallback (%s): %s", model_name, exc)
                    continue

        rewrites = []
        role_hint = f" supporting {job_role} goals" if job_role and job_role != "Not specified" else ""
        for bullet in raw_lines[:6]:
            lower = bullet.lower()
            improved = bullet
            reasons = []

            for weak, strong in self._WEAK_VERB_MAP.items():
                if lower.startswith(weak):
                    remainder = bullet[len(weak):].strip(" :-")
                    improved = f"{strong} {remainder}"
                    reasons.append(f"Replaced passive opener '{weak}' with '{strong}'")
                    break
            else:
                if improved and improved[0].islower():
                    improved = "Engineered and delivered " + improved
                    reasons.append("Added active ownership opener")

            has_metric = bool(re.search(r"\b\d+(?:%|\+|k|m|x)\b", improved.lower()))
            if not has_metric:
                improved = improved.rstrip(".") + f", achieving measurable efficiency or quality gains{role_hint} ([add % / time saved])."
                reasons.append("Added measurable outcome prompt")
            elif not reasons:
                reasons.append("Preserved strong metrics and active voice")

            rewrites.append({
                "original": bullet,
                "improved": improved,
                "reason": "; ".join(reasons),
            })
        return rewrites
    
    def generate_pdf_report(self, analysis_result, candidate_name, job_role):
        """Generate a PDF report of the analysis"""
        try:
            # Import required libraries
            try:
                from reportlab.lib.pagesizes import letter
                from reportlab.lib import colors
                from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image, Flowable, KeepTogether
                from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
                from reportlab.lib.units import inch
                from reportlab.graphics.shapes import Drawing, Rect, String, Line
                from reportlab.graphics.charts.piecharts import Pie
                from reportlab.graphics.charts.barcharts import VerticalBarChart
                from reportlab.graphics.charts.linecharts import HorizontalLineChart
                from reportlab.graphics.charts.legends import Legend
                import io
                import datetime
                import math
            except ImportError as e:
                self._notify("error", f"Error importing PDF libraries: {str(e)}")
                self._notify("info", "Please make sure reportlab is installed: pip install reportlab")
                return self.simple_generate_pdf_report(analysis_result, candidate_name, job_role)
            
            # Validate input data
            if not analysis_result:
                self._notify("error", "No analysis result provided for PDF generation")
                return None

            # Print debug info
            self._notify("info", f"Generating PDF report for {candidate_name} targeting {job_role}")
            
            # Create a buffer for the PDF
            buffer = io.BytesIO()
            
            # Create the PDF document
            doc = SimpleDocTemplate(buffer, pagesize=letter, 
                                   leftMargin=0.5*inch, rightMargin=0.5*inch,
                                   topMargin=0.5*inch, bottomMargin=0.5*inch)
            styles = getSampleStyleSheet()
            
            # Create custom styles
            title_style = ParagraphStyle(
                'Title',
                parent=styles['Heading1'],
                fontSize=20,
                textColor=colors.darkblue,
                spaceAfter=12,
                alignment=1  # Center alignment
            )
            
            subtitle_style = ParagraphStyle(
                'Subtitle',
                parent=styles['Heading2'],
                fontSize=14,
                textColor=colors.darkblue,
                spaceAfter=12,
                alignment=1  # Center alignment
            )
            
            heading_style = ParagraphStyle(
                'Heading',
                parent=styles['Heading2'],
                fontSize=14,
                textColor=colors.white,
                spaceAfter=6,
                backColor=colors.darkblue,
                borderWidth=1,
                borderColor=colors.grey,
                borderPadding=5,
                borderRadius=5,
                alignment=1  # Center alignment
            )
            
            subheading_style = ParagraphStyle(
                'SubHeading',
                parent=styles['Heading3'],
                fontSize=12,
                textColor=colors.darkblue,
                spaceAfter=6,
                borderWidth=0,
                borderPadding=0,
                borderColor=colors.grey,
                borderRadius=0
            )
            
            normal_style = ParagraphStyle(
                'Normal',
                parent=styles['Normal'],
                fontSize=10,
                spaceAfter=6,
                leading=14  # Line spacing
            )
            
            list_item_style = ParagraphStyle(
                'ListItem',
                parent=normal_style,
                leftIndent=20,
                firstLineIndent=-15,
                spaceBefore=2,
                spaceAfter=2
            )
            
            # Create a gauge chart class
            class GaugeChart(Drawing):
                def __init__(self, width, height, score, max_score=100, label=""):
                    Drawing.__init__(self, width, height)
                    self.width = width
                    self.height = height
                    self._score = int(score) if score is not None else 0  # Ensure score is an integer
                    self._max_score = max_score  # Use _max_score to avoid attribute error
                    self._label = label  # Use _label instead of label to avoid attribute error
                    
                    # Determine color based on score percentage
                    score_percent = (self._score / self._max_score) * 100 if self._max_score > 0 else 0
                    if score_percent >= 80:
                        self._color = colors.green
                        self._status = "Excellent"
                    elif score_percent >= 60:
                        self._color = colors.orange
                        self._status = "Good"
                    else:
                        self._color = colors.red
                        self._status = "Needs Improvement"
                    
                    self._draw()
                
                def _draw(self):
                    # Background
                    self.add(Rect(0, 0, self.width, self.height, 
                                 fillColor=colors.white, strokeColor=None))
                    
                    # Draw gauge background (arc)
                    center_x = self.width / 2
                    center_y = self.height / 2 - 10
                    radius = min(center_x, center_y) - 10
                    
                    # Draw the gauge background
                    for i in range(0, 101, 2):
                        angle = math.radians(180 - (i * 1.8))
                        x = center_x + radius * math.cos(angle)
                        y = center_y + radius * math.sin(angle)
                        
                        # Determine color for background segments
                        if i < 60:
                            segment_color = colors.lightgrey
                        elif i < 80:
                            segment_color = colors.lightgrey
                        else:
                            segment_color = colors.lightgrey
                        
                        # Draw a small line for each segment
                        line_length = 5
                        end_x = center_x + (radius + line_length) * math.cos(angle)
                        end_y = center_y + (radius + line_length) * math.sin(angle)
                        
                        self.add(Line(x, y, end_x, end_y, strokeColor=segment_color, strokeWidth=2))
                    
                    # Draw the colored arc for the score
                    score_angle = math.radians(180 - (self._score * 1.8))
                    score_x = center_x + radius * math.cos(score_angle)
                    score_y = center_y + radius * math.sin(score_angle)
                    
                    # Draw needle
                    self.add(Line(center_x, center_y, score_x, score_y, 
                                 strokeColor=self._color, strokeWidth=3))
                    
                    # Draw center circle
                    self.add(Circle(center_x, center_y, 5, 
                                   fillColor=self._color, strokeColor=None))
                    
                    # Draw score text
                    self.add(String(center_x, center_y - 25, f"{self._score}",
                                   fontSize=20, fillColor=self._color, 
                                   textAnchor='middle', fontName='Helvetica-Bold'))
                    
                    # Draw status text
                    self.add(String(center_x, center_y - 40, self._status,
                                   fontSize=12, fillColor=colors.black, 
                                   textAnchor='middle'))
                    
                    # Draw label
                    if self._label:
                        self.add(String(center_x, self.height - 15, self._label,
                                       fontSize=12, fillColor=colors.darkblue, 
                                       textAnchor='middle', fontName='Helvetica-Bold'))
                    
                    # Draw scale markers
                    for i in range(0, 101, 20):
                        angle = math.radians(180 - (i * 1.8))
                        x = center_x + (radius - 15) * math.cos(angle)
                        y = center_y + (radius - 15) * math.sin(angle)
                        
                        self.add(String(x, y, str(i),
                                       fontSize=8, fillColor=colors.black, 
                                       textAnchor='middle'))
            
            # Create a Circle class for the gauge
            class Circle(Rect):
                def __init__(self, cx, cy, r, **kw):
                    Rect.__init__(self, cx-r, cy-r, 2*r, 2*r, **kw)
                    self.rx = self.ry = r
            
            # Create a combined gauge chart class
            class CombinedGaugeChart(Drawing):
                def __init__(self, width, height, resume_score, ats_score, max_score=100):
                    Drawing.__init__(self, width, height)
                    self.width = width
                    self.height = height
                    self._resume_score = resume_score
                    self._ats_score = ats_score
                    self._max_score = max_score
                    
                    # Calculate combined score (weighted average)
                    self._combined_score = int((self._resume_score * 0.6) + (self._ats_score * 0.4))
                    
                    # Determine color based on score percentage
                    if self._combined_score >= 80:
                        self._color = colors.green
                        self._status = "Excellent"
                    elif self._combined_score >= 60:
                        self._color = colors.orange
                        self._status = "Good"
                    else:
                        self._color = colors.red
                        self._status = "Needs Improvement"
                    
                    self._draw()
                
                def _draw(self):
                    # Background
                    self.add(Rect(0, 0, self.width, self.height, 
                                 fillColor=colors.white, strokeColor=None))
                    
                    # Draw gauge background (arc)
                    center_x = self.width / 2
                    center_y = self.height / 2
                    radius = min(center_x, center_y) - 20
                    
                    # Draw the gauge background
                    for i in range(0, 101, 2):
                        angle = math.radians(180 - (i * 1.8))
                        x = center_x + radius * math.cos(angle)
                        y = center_y + radius * math.sin(angle)
                        
                        # Determine color for background segments
                        segment_color = colors.lightgrey
                        
                        # Draw a small line for each segment
                        line_length = 5
                        end_x = center_x + (radius + line_length) * math.cos(angle)
                        end_y = center_y + (radius + line_length) * math.sin(angle)
                        
                        self.add(Line(x, y, end_x, end_y, strokeColor=segment_color, strokeWidth=2))
                    
                    # Draw the colored arc for the combined score
                    score_angle = math.radians(180 - (self._combined_score * 1.8))
                    score_x = center_x + radius * math.cos(score_angle)
                    score_y = center_y + radius * math.sin(score_angle)
                    
                    # Draw needle
                    self.add(Line(center_x, center_y, score_x, score_y, 
                                 strokeColor=self._color, strokeWidth=3))
                    
                    # Draw center circle
                    self.add(Circle(center_x, center_y, 5, 
                                   fillColor=self._color, strokeColor=None))
                    
                    # Draw combined score text
                    self.add(String(center_x, center_y - 25, f"{self._combined_score}",
                                   fontSize=24, fillColor=self._color, 
                                   textAnchor='middle', fontName='Helvetica-Bold'))
                    
                    # Draw status text
                    self.add(String(center_x, center_y - 45, self._status,
                                   fontSize=12, fillColor=colors.black, 
                                   textAnchor='middle'))
                    
                    # Draw individual scores
                    self.add(String(center_x - 60, center_y - 70, f"Resume: {self._resume_score}",
                                   fontSize=10, fillColor=colors.darkblue, 
                                   textAnchor='middle'))
                    
                    self.add(String(center_x + 60, center_y - 70, f"ATS: {self._ats_score}",
                                   fontSize=10, fillColor=colors.darkblue, 
                                   textAnchor='middle'))
                    
                    # Draw "Overall Score" label
                    self.add(String(center_x, self.height - 15, "Overall Score",
                                   fontSize=14, fillColor=colors.darkblue, 
                                   textAnchor='middle', fontName='Helvetica-Bold'))
                    
                    # Draw scale markers
                    for i in range(0, 101, 20):
                        angle = math.radians(180 - (i * 1.8))
                        x = center_x + (radius - 15) * math.cos(angle)
                        y = center_y + (radius - 15) * math.sin(angle)
                        
                        self.add(String(x, y, str(i),
                                       fontSize=8, fillColor=colors.black, 
                                       textAnchor='middle'))
            
            # Create the content
            content = []
            
            # Add a header with date
            current_date = datetime.datetime.now().strftime("%B %d, %Y")
            content.append(Paragraph(f"Resume Analysis Report", title_style))
            content.append(Paragraph(f"Generated on {current_date}", subtitle_style))
            content.append(Spacer(1, 0.25*inch))
            
            # Format candidate name - if it's just "Candidate", add a number
            if not candidate_name or candidate_name.lower() == "candidate" or candidate_name.strip() == "":
                import random
                candidate_name = f"Candidate_{random.randint(1000, 9999)}"
            
            # Add candidate name and job role in a table
            info_data = [
                ["Candidate:", candidate_name],
                ["Target Role:", job_role if job_role else "Not specified"]
            ]
            
            info_table = Table(info_data, colWidths=[1.5*inch, 5*inch])
            info_table.setStyle(TableStyle([
                ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 12),
                ('TEXTCOLOR', (0, 0), (0, -1), colors.darkblue),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 10),
            ]))
            
            content.append(info_table)
            content.append(Spacer(1, 0.25*inch))
            
            # Analysis Content
            analysis_text = analysis_result.get("full_response", "")
            
            # Extract key sections for the executive summary
            strengths = analysis_result.get("strengths", [])
            weaknesses = analysis_result.get("weaknesses", [])
            
            # If strengths and weaknesses are not in the structured data, try to extract from text
            if not strengths:
                if "## Key Strengths" in analysis_text:
                    strengths_section = analysis_text.split("## Key Strengths")[1].split("##")[0].strip()
                    strengths = [clean_markdown(s.strip().replace("- ", "").replace("* ", "").replace("• ", "")) 
                                for s in strengths_section.split("\n") 
                                if s.strip() and (s.strip().startswith("-") or s.strip().startswith("*") or s.strip().startswith("•"))]
                
                # Try another pattern for strengths
                if not strengths and "Key Strengths" in analysis_text:
                    strengths_section = analysis_text.split("Key Strengths")[1]
                    if "Areas for Improvement" in strengths_section:
                        strengths_section = strengths_section.split("Areas for Improvement")[0]
                    
                    # Extract lines that look like list items
                    for line in strengths_section.split("\n"):
                        line = line.strip()
                        if line and (line.startswith("-") or line.startswith("*") or line.startswith("•")):
                            strengths.append(clean_markdown(line.replace("- ", "").replace("* ", "").replace("• ", "")))
                        elif line and ":" in line and not line.startswith("#"):
                            strengths.append(clean_markdown(line))

            if not weaknesses:
                if "## Areas for Improvement" in analysis_text:
                    weaknesses_section = analysis_text.split("## Areas for Improvement")[1].split("##")[0].strip()
                    weaknesses = [clean_markdown(w.strip().replace("- ", "").replace("* ", "").replace("• ", "")) 
                                 for w in weaknesses_section.split("\n") 
                                 if w.strip() and (w.strip().startswith("-") or w.strip().startswith("*") or w.strip().startswith("•"))]
                
                # Try another pattern for weaknesses
                if not weaknesses and "Areas for Improvement" in analysis_text:
                    weaknesses_section = analysis_text.split("Areas for Improvement")[1]
                    if "##" in weaknesses_section:
                        weaknesses_section = weaknesses_section.split("##")[0]
                    
                    # Extract lines that look like list items
                    for line in weaknesses_section.split("\n"):
                        line = line.strip()
                        if line and (line.startswith("-") or line.startswith("*") or line.startswith("•")):
                            weaknesses.append(clean_markdown(line.replace("- ", "").replace("* ", "").replace("• ", "")))
                        elif line and ":" in line and not line.startswith("#"):
                            weaknesses.append(clean_markdown(line))
            
            # Extract scores
            resume_score = analysis_result.get("score", 0)
            if resume_score == 0:
                # Try to get from resume_score
                resume_score = analysis_result.get("resume_score", 0)
                
                # If still 0, try to extract from the analysis text
                if resume_score == 0 and "Resume Score:" in analysis_text:
                    score_match = re.search(r'Resume Score:\s*(\d{1,3})/100', analysis_text)
                    if score_match:
                        resume_score = int(score_match.group(1))
                    else:
                        # Try another pattern
                        score_match = re.search(r'\bResume Score:\s*(\d{1,3})\b', analysis_text)
                        if score_match:
                            resume_score = int(score_match.group(1))
                        else:
                            # Try to find any number after "Resume Score:"
                            score_section = analysis_text.split("Resume Score:")[1].split("\n")[0].strip()
                            score_match = re.search(r'\b(\d{1,3})\b', score_section)
                            if score_match:
                                resume_score = int(score_match.group(1))

            # Ensure resume_score is a valid integer
            resume_score = int(resume_score) if resume_score else 0
            resume_score = max(0, min(resume_score, 100))  # Ensure it's between 0 and 100

            ats_score = analysis_result.get("ats_score", 0)
            model_used = analysis_result.get("model_used", "AI")

            # Add model used information
            model_data = [["Analysis performed by:",model_used]]
            model_table = Table(model_data, colWidths=[1.9*inch, 5*inch])
            model_table.setStyle(TableStyle([
                ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 12),
                ('TEXTCOLOR', (0, 0), (0, -1), colors.darkblue),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 10),
            ]))

            content.append(model_table)
            content.append(Spacer(1, 0.25*inch))

            # Add score gauges
            content.append(Paragraph("Resume Evaluation", heading_style))
            content.append(Spacer(1, 0.1*inch))

            # Create a table with the gauge
            score_table_data = [
                ["Resume Score"],
                [GaugeChart(width=300, height=200, score=resume_score, max_score=100, label="Resume Score")]
            ]
            score_table = Table(score_table_data, colWidths=[6*inch])
            score_table.setStyle(TableStyle([
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('FONTNAME', (0, 0), (0, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (0, 0), 14),
                ('TEXTCOLOR', (0, 0), (0, 0), colors.darkblue),
                ('BOTTOMPADDING', (0, 0), (0, 0), 10),
            ]))

            content.append(score_table)
            content.append(Spacer(1, 0.25*inch))

            # Add Executive Summary section
            content.append(Paragraph("Executive Summary", heading_style))
            content.append(Spacer(1, 0.1*inch))

            # Extract overall assessment
            overall_assessment = ""
            if "## Overall Assessment" in analysis_text:
                overall_section = analysis_text.split("## Overall Assessment")[1].split("##")[0].strip()
                overall_assessment = clean_markdown(overall_section)

            content.append(Paragraph(overall_assessment, normal_style))
            content.append(Spacer(1, 0.2*inch))

            # Key Strengths and Areas for Improvement section
            content.append(Paragraph("Key Strengths and Areas for Improvement", subheading_style))
            content.append(Spacer(1, 0.1*inch))

            if strengths or weaknesses:
                # Create data for strengths and weaknesses
                sw_data = [["Key Strengths", "Areas for Improvement"]]
                
                # Get max length of strengths and weaknesses
                max_len = max(len(strengths), len(weaknesses), 1)
                
                for i in range(max_len):
                    strength = f"• {clean_markdown(strengths[i])}" if i < len(strengths) else ""
                    weakness = f"• {clean_markdown(weaknesses[i])}" if i < len(weaknesses) else ""
                    sw_data.append([
                        Paragraph(strength, list_item_style) if strength else "",
                        Paragraph(weakness, list_item_style) if weakness else ""
                    ])
                
                sw_table = Table(sw_data, colWidths=[3*inch, 3*inch])
                sw_table.setStyle(TableStyle([
                    ('BACKGROUND', (0, 0), (0, 0), colors.lightgreen),
                    ('BACKGROUND', (1, 0), (1, 0), colors.salmon),
                    ('TEXTCOLOR', (0, 0), (1, 0), colors.black),
                    ('ALIGN', (0, 0), (1, 0), 'CENTER'),
                    ('FONTNAME', (0, 0), (1, 0), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (1, 0), 12),
                    ('BOTTOMPADDING', (0, 0), (1, 0), 10),
                    ('GRID', (0, 0), (1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ]))
                
                content.append(sw_table)
            else:
                # Add empty strengths and weaknesses with a message
                empty_data = [
                    ["Key Strengths", "Areas for Improvement"],
                    [
                        Paragraph("No specific strengths identified in the analysis.", normal_style),
                        Paragraph("No specific areas for improvement identified in the analysis.", normal_style)
                    ]
                ]
                empty_table = Table(empty_data, colWidths=[3*inch, 3*inch])
                empty_table.setStyle(TableStyle([
                    ('BACKGROUND', (0, 0), (0, 0), colors.lightgreen),
                    ('BACKGROUND', (1, 0), (1, 0), colors.salmon),
                    ('TEXTCOLOR', (0, 0), (1, 0), colors.black),
                    ('ALIGN', (0, 0), (1, 0), 'CENTER'),
                    ('FONTNAME', (0, 0), (1, 0), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (1, 0), 12),
                    ('BOTTOMPADDING', (0, 0), (1, 0), 10),
                    ('GRID', (0, 0), (1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ]))
                
                content.append(empty_table)

            content.append(Spacer(1, 0.25*inch))
            
            # Add Detailed Analysis section
            content.append(Paragraph("Detailed Analysis", heading_style))
            content.append(Spacer(1, 0.1*inch))
            
            # Parse the markdown-like content
            sections = analysis_text.split("##")
            
            # Define sections to include in detailed analysis
            detailed_sections = [
                "Professional Profile Analysis",
                "Skills Analysis",
                "Experience Analysis",
                "Education Analysis",
                "ATS Optimization Assessment",
                "Role Alignment Analysis",
                "Job Match Analysis"
            ]
            
            for section in sections:
                if not section.strip():
                    continue
                
                # Extract section title and content
                lines = section.strip().split("\n")
                section_title = lines[0].strip()
                
                # Skip sections we don't want in the detailed analysis
                if section_title not in detailed_sections and section_title != "Overall Assessment":
                    continue
                
                # Skip Overall Assessment as we've already included it
                if section_title == "Overall Assessment":
                    continue
                
                section_content = "\n".join(lines[1:]).strip()
                
                # Add section title
                content.append(Paragraph(section_title, subheading_style))
                content.append(Spacer(1, 0.1*inch))
                
                # Process content based on section
                if section_title == "Skills Analysis":
                    # Extract current and missing skills
                    current_skills = []
                    missing_skills = []
                    
                    if "Current Skills" in section_content:
                        current_part = section_content.split("Current Skills")[1]
                        if "Missing Skills" in current_part:
                            current_part = current_part.split("Missing Skills")[0]
                        
                        for line in current_part.split("\n"):
                            if line.strip() and ("-" in line or "*" in line or "•" in line):
                                skill = line.replace("-", "").replace("*", "").replace("•", "").strip()
                                if skill:
                                    current_skills.append(skill)
                    
                    if "Missing Skills" in section_content:
                        missing_part = section_content.split("Missing Skills")[1]
                        for line in missing_part.split("\n"):
                            if line.strip() and ("-" in line or "*" in line or "•" in line):
                                skill = line.replace("-", "").replace("*", "").replace("•", "").strip()
                                if skill:
                                    missing_skills.append(skill)
                    
                    # Create skills table with better formatting
                    if current_skills or missing_skills:
                        # Create paragraphs for each skill to ensure proper wrapping
                        current_skill_paragraphs = [Paragraph(skill, normal_style) for skill in current_skills]
                        missing_skill_paragraphs = [Paragraph(skill, normal_style) for skill in missing_skills]
                        
                        # Make sure both lists have the same length
                        max_len = max(len(current_skill_paragraphs), len(missing_skill_paragraphs))
                        current_skill_paragraphs.extend([Paragraph("", normal_style)] * (max_len - len(current_skill_paragraphs)))
                        missing_skill_paragraphs.extend([Paragraph("", normal_style)] * (max_len - len(missing_skill_paragraphs)))
                        
                        # Create data for the table
                        data = [["Current Skills", "Missing Skills"]]
                        for i in range(max_len):
                            data.append([current_skill_paragraphs[i], missing_skill_paragraphs[i]])
                        
                        # Create the table with fixed column widths
                        table = Table(data, colWidths=[3*inch, 3*inch])
                        table.setStyle(TableStyle([
                            ('BACKGROUND', (0, 0), (1, 0), colors.lightgreen),
                            ('TEXTCOLOR', (0, 0), (1, 0), colors.black),
                            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                            ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
                            ('GRID', (0, 0), (-1, -1), 1, colors.black),
                            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                            ('LEFTPADDING', (0, 0), (-1, -1), 10),
                            ('RIGHTPADDING', (0, 0), (-1, -1), 10),
                        ]))
                        
                        content.append(table)
                    
                    # We no longer need to add skill proficiency outside the table
                    # as it's now included in the table itself
                elif section_title == "ATS Optimization Assessment":
                    # Special handling for ATS Optimization Assessment
                    ats_score_line = ""
                    ats_content = []
                    
                    # Extract ATS score if present
                    for line in section_content.split("\n"):
                        if "ATS Score:" in line:
                            ats_score_line = clean_markdown(line)
                        elif line.strip():
                            # Check if it's a list item
                            if line.strip().startswith("-") or line.strip().startswith("*") or line.strip().startswith("•"):
                                ats_content.append("• " + clean_markdown(line.strip()[1:].strip()))
                            else:
                                ats_content.append(clean_markdown(line))
                    
                    # Add ATS score line if found
                    if ats_score_line:
                        content.append(Paragraph(ats_score_line, normal_style))
                        content.append(Spacer(1, 0.1*inch))
                    
                    # Add the rest of the ATS content
                    for para in ats_content:
                        if para.startswith("• "):
                            content.append(Paragraph(para, list_item_style))
                        else:
                            content.append(Paragraph(para, normal_style))
                else:
                    # Process regular paragraphs
                    paragraphs = section_content.split("\n")
                    for para in paragraphs:
                        if para.strip():
                            # Check if it's a list item
                            if para.strip().startswith("-") or para.strip().startswith("*") or para.strip().startswith("•"):
                                para = "• " + clean_markdown(para.strip()[1:].strip())
                                content.append(Paragraph(para, list_item_style))
                            else:
                                content.append(Paragraph(clean_markdown(para), normal_style))
                
                content.append(Spacer(1, 0.2*inch))
            
            # Add course recommendations
            course_recommendations = []
            
            # Try to get course recommendations from different sources
            if "suggestions" in analysis_result:
                course_recommendations = analysis_result.get("suggestions", [])
            
            # If still no recommendations, try to extract from text
            if not course_recommendations and "## Recommended Courses" in analysis_text:
                recommendations_section = analysis_text.split("## Recommended Courses")[1].split("##")[0].strip()
                course_recommendations = [clean_markdown(r.strip().replace("- ", "").replace("* ", "").replace("• ", "")) 
                              for r in recommendations_section.split("\n") 
                              if r.strip() and (r.strip().startswith("-") or r.strip().startswith("*") or r.strip().startswith("•"))]
            
            # Try another pattern for course recommendations
            if not course_recommendations and "Recommended Courses" in analysis_text:
                recommendations_section = analysis_text.split("Recommended Courses")[1]
                if "##" in recommendations_section:
                    recommendations_section = recommendations_section.split("##")[0]
                
                # Extract lines that look like list items
                for line in recommendations_section.split("\n"):
                    line = line.strip()
                    if line and ":" in line and not line.startswith("#"):
                        course_recommendations.append(clean_markdown(line))
            
            content.append(Paragraph("Recommended Courses & Certifications", subheading_style))
            
            if course_recommendations:
                # Create a table for course recommendations with better formatting
                course_data = [["Recommended Courses & Certifications"]]  # Add header row
                
                for course in course_recommendations:
                    # Clean the course text and ensure it doesn't have any markdown formatting
                    cleaned_course = clean_markdown(course)
                    course_data.append([Paragraph(f"• {cleaned_course}", list_item_style)])
                
                course_table = Table(course_data, colWidths=[6*inch])
                course_table.setStyle(TableStyle([
                    ('BACKGROUND', (0, 0), (0, 0), colors.lightblue),
                    ('TEXTCOLOR', (0, 0), (0, 0), colors.black),
                    ('ALIGN', (0, 0), (0, 0), 'CENTER'),  # Center the header
                    ('ALIGN', (0, 1), (0, -1), 'LEFT'),   # Left-align the content
                    ('FONTNAME', (0, 0), (0, 0), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (0, 0), 12),
                    ('BOTTOMPADDING', (0, 0), (0, 0), 10),
                    ('GRID', (0, 0), (0, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (0, -1), 'TOP'),
                ]))
                
                content.append(course_table)
            else:
                # If still no recommendations, add a text section instead of generic courses
                content.append(Paragraph("Based on your resume and target role, consider the following types of courses and certifications:", normal_style))
                content.append(Spacer(1, 0.1*inch))
                
                # Add role-specific recommendations based on job_role
                role_specific_courses = []
                if "data" in job_role.lower() or "scientist" in job_role.lower() or "analyst" in job_role.lower():
                    role_specific_courses = [
                        "Data Science Specialization (Coursera/edX)",
                        "Machine Learning (Coursera/edX)",
                        "Deep Learning Specialization (Coursera)",
                        "Big Data Technologies (Cloud Provider Certifications)",
                        "Statistical Modeling and Inference",
                        "Data Visualization with Tableau/Power BI"
                    ]
                elif "developer" in job_role.lower() or "engineer" in job_role.lower() or "programming" in job_role.lower():
                    role_specific_courses = [
                        "Full Stack Web Development (Udemy/Coursera)",
                        "Cloud Certifications (AWS/Azure/GCP)",
                        "DevOps and CI/CD Pipelines",
                        "Software Architecture and Design Patterns",
                        "Agile and Scrum Methodologies",
                        "Mobile App Development"
                    ]
                elif "security" in job_role.lower() or "cyber" in job_role.lower():
                    role_specific_courses = [
                        "Certified Information Systems Security Professional (CISSP)",
                        "Certified Ethical Hacker (CEH)",
                        "CompTIA Security+",
                        "Offensive Security Certified Professional (OSCP)",
                        "Cloud Security Certifications",
                        "Security Operations and Incident Response"
                    ]
                else:
                    # Generic professional development courses
                    role_specific_courses = [
                        "LinkedIn Learning - Professional Skills Development",
                        "Coursera - Career Development Specialization",
                        "Udemy - Job Interview Skills Training",
                        "Project Management Professional (PMP)",
                        "Leadership and Management Skills",
                        "Technical Writing and Communication"
                    ]
                
                # Create a table for role-specific courses
                course_data = []
                for course in role_specific_courses:
                    course_data.append([Paragraph(f"• {clean_markdown(course)}", list_item_style)])
                
                course_table = Table(course_data, colWidths=[6*inch])
                course_table.setStyle(TableStyle([
                    ('BACKGROUND', (0, 0), (0, 0), colors.lightblue),
                    ('TEXTCOLOR', (0, 0), (0, 0), colors.black),
                    ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
                    ('FONTNAME', (0, 0), (-1, 0), 'Helvetica'),
                    ('BOTTOMPADDING', (0, 0), (-1, 0), 10),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                ]))
                
                content.append(course_table)
            
            content.append(Spacer(1, 0.2*inch))
            
            # Add footer with page numbers
            def add_page_number(canvas, doc):
                canvas.saveState()
                canvas.setFont('Helvetica', 9)
                page_num = canvas.getPageNumber()
                text = f"Page {page_num}"
                canvas.drawRightString(7.5*inch, 0.25*inch, text)
                
                # Add generation date at the bottom
                canvas.setFont('Helvetica', 9)
                date_text = f"Generated on: {datetime.datetime.now().strftime('%B %d, %Y')}"
                canvas.drawString(0.5*inch, 0.25*inch, date_text)
                
                canvas.restoreState()
            
            # Build the PDF
            doc.build(content, onFirstPage=add_page_number, onLaterPages=add_page_number)
            
            # Get the PDF from the buffer
            buffer.seek(0)
            return buffer
        
        except Exception as e:
            self._notify("error", f"Error generating simple PDF report: {str(e)}")
            import traceback
            self._notify("code", traceback.format_exc())
            return None

    def extract_skills_from_analysis(self, analysis_text):
        """Extract skills from the analysis text"""
        skills = []

        try:
            if "Current Skills" in analysis_text:
                skills_section = analysis_text.split("Current Skills")[1]
                if "##" in skills_section:
                    skills_section = skills_section.split("##")[0]

                for line in skills_section.split("\n"):
                    if line.strip() and ("-" in line or "*" in line or "•" in line):
                        skill = line.replace("-", "").replace("*", "").replace("•", "").strip()
                        if skill:
                            skills.append(skill)
        except Exception as e:
            self._notify("warning", f"Error extracting skills: {str(e)}")

        return skills

    def extract_missing_skills_from_analysis(self, analysis_text):
        """Extract missing skills from the analysis text"""
        missing_skills = []

        try:
            if "Missing Skills" in analysis_text:
                missing_section = analysis_text.split("Missing Skills")[1]
                if "##" in missing_section:
                    missing_section = missing_section.split("##")[0]

                for line in missing_section.split("\n"):
                    if line.strip() and ("-" in line or "*" in line or "•" in line):
                        skill = line.replace("-", "").replace("*", "").replace("•", "").strip()
                        if skill:
                            missing_skills.append(skill)
        except Exception as e:
            self._notify("warning", f"Error extracting missing skills: {str(e)}")

        return missing_skills
    
    def _extract_score_from_text(self, analysis_text):
        """Extract the resume score from the analysis text"""
        try:
            # Look for the Resume Score section
            if "## Resume Score" in analysis_text:
                score_section = analysis_text.split("## Resume Score")[1].strip()
                # Extract the first number found
                score_match = re.search(r'Resume Score:\s*(\d{1,3})/100', score_section)
                if score_match:
                    score = int(score_match.group(1))
                    # Ensure score is within valid range
                    return max(0, min(score, 100))
                
                # Try another pattern if the first one doesn't match
                score_match = re.search(r'\b(\d{1,3})\b', score_section)
                if score_match:
                    score = int(score_match.group(1))
                    # Ensure score is within valid range
                    return max(0, min(score, 100))
            
            # If no score found in Resume Score section, try to find it elsewhere
            score_match = re.search(r'Resume Score:\s*(\d{1,3})/100', analysis_text)
            if score_match:
                score = int(score_match.group(1))
                return max(0, min(score, 100))
                
            return 0
        except Exception as e:
            print(f"Error extracting score: {str(e)}")
            return 0
            
    def _extract_ats_score_from_text(self, analysis_text):
        """Extract the ATS score from the analysis text"""
        try:
            # Look for the ATS Score in the ATS Optimization Assessment section
            if "## ATS Optimization Assessment" in analysis_text:
                ats_section = analysis_text.split("## ATS Optimization Assessment")[1].split("##")[0].strip()
                # Extract the score using regex
                score_match = re.search(r'ATS Score:\s*(\d{1,3})/100', ats_section)
                if score_match:
                    score = int(score_match.group(1))
                    # Ensure score is within valid range
                    return max(0, min(score, 100))
            return 0
        except Exception as e:
            print(f"Error extracting ATS score: {str(e)}")
            return 0
            
    def analyze_resume(self, resume_text, job_role=None, role_info=None, model="Google Gemini"):
        """
        Analyze a resume using the specified AI model
        
        Parameters:
        - resume_text: The text content of the resume
        - job_role: The target job role
        - role_info: Additional information about the job role
        - model: The AI model to use ("Google Gemini" or "Anthropic Claude")
        
        Returns:
        - Dictionary containing analysis results
        """
        import traceback
        
        try:
            job_description = None
            if role_info:
                job_description = f"""
                Role: {job_role}
                Description: {role_info.get('description', '')}
                Required Skills: {', '.join(role_info.get('required_skills', []))}
                """
            
            # Choose the appropriate model for analysis
            if model == "Google Gemini":
                result = self.analyze_resume_with_gemini(resume_text, job_description, job_role)
                model_used = "Google Gemini"
            else:
                # Fallback to Gemini / rule-based analyzer when unsupported model name is requested
                result = self.analyze_resume_with_gemini(resume_text, job_description, job_role)
                model_used = "Google Gemini"
            
            # Process the result to extract structured information
            analysis_text = result.get("analysis", "")
            
            # Extract strengths
            strengths = []
            if "## Key Strengths" in analysis_text:
                strengths_section = analysis_text.split("## Key Strengths")[1].split("##")[0].strip()
                strengths = [clean_markdown(s.strip().replace("- ", "").replace("* ", "").replace("• ", "")) 
                            for s in strengths_section.split("\n") 
                            if s.strip() and (s.strip().startswith("-") or s.strip().startswith("*") or s.strip().startswith("•"))]
            
            # Extract weaknesses/areas for improvement
            weaknesses = []
            if "## Areas for Improvement" in analysis_text:
                weaknesses_section = analysis_text.split("## Areas for Improvement")[1].split("##")[0].strip()
                weaknesses = [clean_markdown(w.strip().replace("- ", "").replace("* ", "").replace("• ", "")) 
                             for w in weaknesses_section.split("\n") 
                             if w.strip() and (w.strip().startswith("-") or w.strip().startswith("*") or w.strip().startswith("•"))]
            
            # Extract suggestions/recommendations
            suggestions = []
            if "## Recommended Courses" in analysis_text:
                suggestions_section = analysis_text.split("## Recommended Courses")[1].split("##")[0].strip()
                suggestions = [clean_markdown(s.strip().replace("- ", "").replace("* ", "").replace("• ", "")) 
                                 for s in suggestions_section.split("\n") 
                                 if s.strip() and (s.strip().startswith("-") or s.strip().startswith("*") or s.strip().startswith("•"))]
            
            # Extract score
            score = result.get("resume_score", 0)
            if not score:
                score = self._extract_score_from_text(analysis_text)
            
            # Extract ATS score
            ats_score = self._extract_ats_score_from_text(analysis_text)
            
            # Return structured analysis
            return {
                "score": score,
                "ats_score": ats_score,
                "strengths": strengths,
                "weaknesses": weaknesses,
                "suggestions": suggestions,
                "full_response": analysis_text,
                "model_used": model_used,
                "fallback_used": result.get("fallback_used", False),
                "analysis_mode": result.get("analysis_mode", "gemini_ai"),
            }

        except Exception as e:
            logger.exception("Error in analyze_resume: %s", e)
            return {
                "error": f"Analysis failed: {str(e)}",
                "score": 0,
                "ats_score": 0,
                "strengths": ["Unable to analyze resume due to an error."],
                "weaknesses": ["Unable to analyze resume due to an error."],
                "suggestions": ["Try again with a different model or check your resume format."],
                "full_response": f"Error: {str(e)}",
                "model_used": "Error"
            } 

    def simple_generate_pdf_report(self, analysis_result, candidate_name, job_role):
        """Generate a simple PDF report without complex charts as a fallback"""
        try:
            # Import required libraries
            try:
                from reportlab.lib.pagesizes import letter
                from reportlab.lib import colors
                from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image, Flowable, KeepTogether
                from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
                from reportlab.lib.units import inch
                from reportlab.graphics.shapes import Drawing, Rect, String, Line
                from reportlab.graphics.charts.piecharts import Pie
                from reportlab.graphics.charts.barcharts import VerticalBarChart
                from reportlab.graphics.charts.linecharts import HorizontalLineChart
                from reportlab.graphics.charts.legends import Legend
                import io
                import datetime
                import math
            except ImportError as e:
                self._notify("error", f"Error importing PDF libraries: {str(e)}")
                self._notify("info", "Please make sure reportlab is installed: pip install reportlab")
                return None
            
            # Validate input data
            if not analysis_result:
                self._notify("error", "No analysis result provided for PDF generation")
                return None
                
            # Create a buffer for the PDF
            buffer = io.BytesIO()
            
            # Create the PDF document
            doc = SimpleDocTemplate(buffer, pagesize=letter, 
                                   leftMargin=0.5*inch, rightMargin=0.5*inch,
                                   topMargin=0.5*inch, bottomMargin=0.5*inch)
            styles = getSampleStyleSheet()
            
            # Create custom styles
            title_style = ParagraphStyle(
                'Title',
                parent=styles['Heading1'],
                fontSize=20,
                textColor=colors.darkblue,
                spaceAfter=12,
                alignment=1  # Center alignment
            )
            
            subtitle_style = ParagraphStyle(
                'Subtitle',
                parent=styles['Heading2'],
                fontSize=14,
                textColor=colors.darkblue,
                spaceAfter=12,
                alignment=1  # Center alignment
            )
            
            heading_style = ParagraphStyle(
                'Heading',
                parent=styles['Heading2'],
                fontSize=14,
                textColor=colors.white,
                spaceAfter=6,
                backColor=colors.darkblue,
                borderWidth=1,
                borderColor=colors.grey,
                borderPadding=5,
                borderRadius=5,
                alignment=1  # Center alignment
            )
            
            subheading_style = ParagraphStyle(
                'SubHeading',
                parent=styles['Heading3'],
                fontSize=12,
                textColor=colors.darkblue,
                spaceAfter=6
            )
            
            normal_style = ParagraphStyle(
                'Normal',
                parent=styles['Normal'],
                fontSize=10,
                spaceAfter=6,
                leading=14  # Line spacing
            )
            
            list_item_style = ParagraphStyle(
                'ListItem',
                parent=normal_style,
                leftIndent=20,
                firstLineIndent=-15,
                spaceBefore=2,
                spaceAfter=2
            )
            
            # Create a simple gauge chart class
            class SimpleGaugeChart(Flowable):
                def __init__(self, score, width=300, height=200, label="Resume Score"):
                    Flowable.__init__(self)
                    self.score = int(score) if score is not None else 0  # Ensure score is an integer
                    self.width = width
                    self.height = height
                    self.label = label
                    
                    # Determine color based on score percentage
                    if self.score >= 80:
                        self.color = colors.green
                        self.status = "Excellent"
                    elif self.score >= 60:
                        self.color = colors.orange
                        self.status = "Good"
                    else:
                        self.color = colors.red
                        self.status = "Needs Improvement"
                
                def draw(self):
                    # Draw the gauge
                    canvas = self.canv
                    canvas.saveState()
                    
                    # Draw gauge background (semi-circle)
                    center_x = self.width / 2
                    center_y = self.height / 2
                    radius = min(center_x, center_y) - 30
                    
                    # Draw the gauge background
                    canvas.setFillColor(colors.lightgrey)
                    canvas.setStrokeColor(colors.grey)
                    canvas.setLineWidth(1)
                    
                    # Draw the semi-circle background
                    p = canvas.beginPath()
                    p.moveTo(center_x, center_y)
                    p.arcTo(center_x - radius, center_y - radius, center_x + radius, center_y + radius, 0, 180)
                    p.lineTo(center_x, center_y)
                    p.close()
                    canvas.drawPath(p, fill=1, stroke=1)
                    
                    # Draw the colored arc for the score
                    if self.score > 0:  # Only draw if score > 0
                        angle = 180 * self.score / 100
                        p = canvas.beginPath()
                        p.moveTo(center_x, center_y)
                        p.arcTo(center_x - radius, center_y - radius, center_x + radius, center_y + radius, 180, 180-angle)
                        p.lineTo(center_x, center_y)
                        p.close()
                        canvas.setFillColor(self.color)
                        canvas.drawPath(p, fill=1, stroke=0)
                    
                    # Draw score text
                    canvas.setFillColor(self.color)
                    canvas.setFont("Helvetica-Bold", 24)
                    canvas.drawCentredString(center_x, center_y - 15, f"{self.score}")
                    
                    # Draw status text
                    canvas.setFillColor(self.color)
                    canvas.setFont("Helvetica", 12)
                    canvas.drawCentredString(center_x, center_y - 35, self.status)
                    
                    # Draw "Resume Score" label
                    canvas.setFillColor(colors.darkblue)
                    canvas.setFont("Helvetica-Bold", 14)
                    canvas.drawCentredString(center_x, self.height - 20, self.label)
                    
                    # Draw scale markers
                    canvas.setStrokeColor(colors.black)
                    canvas.setLineWidth(1)
                    for i in range(0, 101, 20):
                        angle_rad = math.radians(180 - (i * 1.8))
                        x = center_x + radius * math.cos(angle_rad)
                        y = center_y + radius * math.sin(angle_rad)
                        
                        # Draw tick marks
                        x2 = center_x + (radius - 5) * math.cos(angle_rad)
                        y2 = center_y + (radius - 5) * math.sin(angle_rad)
                        canvas.line(x, y, x2, y2)
                        
                        # Draw numbers
                        canvas.setFont("Helvetica", 8)
                        num_x = center_x + (radius - 15) * math.cos(angle_rad)
                        num_y = center_y + (radius - 15) * math.sin(angle_rad)
                        canvas.drawCentredString(num_x, num_y, str(i))
                    
                    canvas.restoreState()
                
                def wrap(self, availWidth, availHeight):
                    return (self.width, self.height)
            
            # Create the content
            content = []
            
            # Add a header with date
            current_date = datetime.datetime.now().strftime("%B %d, %Y")
            content.append(Paragraph(f"Resume Analysis Report", title_style))
            content.append(Paragraph(f"Generated on {current_date}", subtitle_style))
            content.append(Spacer(1, 0.25*inch))
            
            # Format candidate name - if it's just "Candidate", add a number
            if not candidate_name or candidate_name.lower() == "candidate" or candidate_name.strip() == "":
                import random
                candidate_name = f"Candidate_{random.randint(1000, 9999)}"
            
            # Add candidate name and job role in a table
            info_data = [
                ["Candidate:", candidate_name],
                ["Target Role:", job_role if job_role else "Not specified"]
            ]
            
            info_table = Table(info_data, colWidths=[1.5*inch, 5*inch])
            info_table.setStyle(TableStyle([
                ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 12),
                ('TEXTCOLOR', (0, 0), (0, -1), colors.darkblue),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 10),
            ]))
            
            content.append(info_table)
            content.append(Spacer(1, 0.25*inch))
            
            # Add model used information with proper spacing
            model_used = analysis_result.get("model_used", "AI")
            model_data = [["Analysis performed by:\u2003\u2003\u2003", "", model_used]]
            model_table = Table(model_data, colWidths=[3.5*inch, 1*inch, 5*inch])
            model_table.setStyle(TableStyle([
                ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 12),
                ('TEXTCOLOR', (0, 0), (0, -1), colors.darkblue),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 20),
            ]))
            
            content.append(model_table)
            content.append(Spacer(1, 0.25*inch))
            
            # Add Resume Evaluation section
            content.append(Paragraph("Resume Evaluation", heading_style))
            content.append(Spacer(1, 0.1*inch))
            
            # Extract scores
            resume_score = analysis_result.get("score", 0)
            if resume_score == 0:
                # Try to get from resume_score
                resume_score = analysis_result.get("resume_score", 0)
                
                # If still 0, try to extract from the analysis text
                if resume_score == 0 and "Resume Score:" in analysis_text:
                    score_match = re.search(r'Resume Score:\s*(\d{1,3})/100', analysis_text)
                    if score_match:
                        resume_score = int(score_match.group(1))
                    else:
                        # Try another pattern
                        score_match = re.search(r'\bResume Score:\s*(\d{1,3})\b', analysis_text)
                        if score_match:
                            resume_score = int(score_match.group(1))
                        else:
                            # Try to find any number after "Resume Score:"
                            score_section = analysis_text.split("Resume Score:")[1].split("\n")[0].strip()
                            score_match = re.search(r'\b(\d{1,3})\b', score_section)
                            if score_match:
                                resume_score = int(score_match.group(1))

            # Ensure resume_score is a valid integer
            resume_score = int(resume_score) if resume_score else 0
            resume_score = max(0, min(resume_score, 100))  # Ensure it's between 0 and 100

            # Create a table with the simple gauge
            score_table_data = [
                ["Resume Score"],
                [SimpleGaugeChart(score=resume_score, width=300, height=200, label="Resume Score")]
            ]
            
            score_table = Table(score_table_data, colWidths=[6*inch])
            score_table.setStyle(TableStyle([
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('FONTNAME', (0, 0), (0, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (0, 0), 14),
                ('TEXTCOLOR', (0, 0), (0, 0), colors.darkblue),
                ('BOTTOMPADDING', (0, 0), (0, 0), 10),
            ]))
            
            content.append(score_table)
            content.append(Spacer(1, 0.25*inch))
            
            # Add Executive Summary section
            content.append(Paragraph("Executive Summary", heading_style))
            content.append(Spacer(1, 0.1*inch))
            
            # Extract overall assessment
            analysis_text = analysis_result.get("full_response", "")
            if not analysis_text:
                analysis_text = analysis_result.get("analysis", "")
                
            overall_assessment = ""
            if "## Overall Assessment" in analysis_text:
                overall_section = analysis_text.split("## Overall Assessment")[1].split("##")[0].strip()
                overall_assessment = clean_markdown(overall_section)
            
            content.append(Paragraph(overall_assessment, normal_style))
            content.append(Spacer(1, 0.2*inch))
            
            # Key Strengths and Areas for Improvement section
            content.append(Paragraph("Key Strengths and Areas for Improvement", subheading_style))
            content.append(Spacer(1, 0.1*inch))

            if strengths or weaknesses:
                # Create data for strengths and weaknesses
                sw_data = [["Key Strengths", "Areas for Improvement"]]
                
                # Get max length of strengths and weaknesses
                max_len = max(len(strengths), len(weaknesses), 1)
                
                for i in range(max_len):
                    strength = f"• {clean_markdown(strengths[i])}" if i < len(strengths) else ""
                    weakness = f"• {clean_markdown(weaknesses[i])}" if i < len(weaknesses) else ""
                    sw_data.append([
                        Paragraph(strength, list_item_style) if strength else "",
                        Paragraph(weakness, list_item_style) if weakness else ""
                    ])
                
                sw_table = Table(sw_data, colWidths=[3*inch, 3*inch])
                sw_table.setStyle(TableStyle([
                    ('BACKGROUND', (0, 0), (0, 0), colors.lightgreen),
                    ('BACKGROUND', (1, 0), (1, 0), colors.salmon),
                    ('TEXTCOLOR', (0, 0), (1, 0), colors.black),
                    ('ALIGN', (0, 0), (1, 0), 'CENTER'),
                    ('FONTNAME', (0, 0), (1, 0), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (1, 0), 12),
                    ('BOTTOMPADDING', (0, 0), (1, 0), 10),
                    ('GRID', (0, 0), (1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ]))
                
                content.append(sw_table)
            else:
                # Add empty strengths and weaknesses with a message
                empty_data = [
                    ["Key Strengths", "Areas for Improvement"],
                    [
                        Paragraph("No specific strengths identified in the analysis.", normal_style),
                        Paragraph("No specific areas for improvement identified in the analysis.", normal_style)
                    ]
                ]
                empty_table = Table(empty_data, colWidths=[3*inch, 3*inch])
                empty_table.setStyle(TableStyle([
                    ('BACKGROUND', (0, 0), (0, 0), colors.lightgreen),
                    ('BACKGROUND', (1, 0), (1, 0), colors.salmon),
                    ('TEXTCOLOR', (0, 0), (1, 0), colors.black),
                    ('ALIGN', (0, 0), (1, 0), 'CENTER'),
                    ('FONTNAME', (0, 0), (1, 0), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (1, 0), 12),
                    ('BOTTOMPADDING', (0, 0), (1, 0), 10),
                    ('GRID', (0, 0), (1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ]))
                
                content.append(empty_table)

            content.append(Spacer(1, 0.25*inch))
            
            # Use the process_sections method to handle detailed analysis
            content = self.process_sections(analysis_text, content, normal_style, list_item_style, subheading_style, heading_style, clean_markdown)
            
            # Add course recommendations
            course_recommendations = []
            
            # Try to get course recommendations from different sources
            if "suggestions" in analysis_result:
                course_recommendations = analysis_result.get("suggestions", [])
            
            # If still no recommendations, try to extract from text
            if not course_recommendations and "## Recommended Courses" in analysis_text:
                recommendations_section = analysis_text.split("## Recommended Courses")[1].split("##")[0].strip()
                course_recommendations = [clean_markdown(r.strip().replace("- ", "").replace("* ", "").replace("• ", "")) 
                              for r in recommendations_section.split("\n") 
                              if r.strip() and (r.strip().startswith("-") or r.strip().startswith("*") or r.strip().startswith("•"))]
            
            # Try another pattern for course recommendations
            if not course_recommendations and "Recommended Courses" in analysis_text:
                recommendations_section = analysis_text.split("Recommended Courses")[1]
                if "##" in recommendations_section:
                    recommendations_section = recommendations_section.split("##")[0]
                
                # Extract lines that look like list items
                for line in recommendations_section.split("\n"):
                    line = line.strip()
                    if line and ":" in line and not line.startswith("#"):
                        course_recommendations.append(clean_markdown(line))
            
            content.append(Paragraph("Recommended Courses & Certifications", subheading_style))
            
            if course_recommendations:
                # Create a table for course recommendations with better formatting
                course_data = [["Recommended Courses & Certifications"]]  # Add header row
                
                for course in course_recommendations:
                    # Clean the course text and ensure it doesn't have any markdown formatting
                    cleaned_course = clean_markdown(course)
                    course_data.append([Paragraph(f"• {cleaned_course}", list_item_style)])
                
                course_table = Table(course_data, colWidths=[6*inch])
                course_table.setStyle(TableStyle([
                    ('BACKGROUND', (0, 0), (0, 0), colors.lightblue),
                    ('TEXTCOLOR', (0, 0), (0, 0), colors.black),
                    ('ALIGN', (0, 0), (0, 0), 'CENTER'),  # Center the header
                    ('ALIGN', (0, 1), (0, -1), 'LEFT'),   # Left-align the content
                    ('FONTNAME', (0, 0), (0, 0), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (0, 0), 12),
                    ('BOTTOMPADDING', (0, 0), (0, 0), 10),
                    ('GRID', (0, 0), (0, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (0, -1), 'TOP'),
                ]))
                
                content.append(course_table)
            else:
                # If still no recommendations, add a text section instead of generic courses
                content.append(Paragraph("Based on your resume and target role, consider the following types of courses and certifications:", normal_style))
                content.append(Spacer(1, 0.1*inch))
                
                # Add role-specific recommendations based on job_role
                role_specific_courses = []
                if "data" in job_role.lower() or "scientist" in job_role.lower() or "analyst" in job_role.lower():
                    role_specific_courses = [
                        "Data Science Specialization (Coursera/edX)",
                        "Machine Learning (Coursera/edX)",
                        "Deep Learning Specialization (Coursera)",
                        "Big Data Technologies (Cloud Provider Certifications)",
                        "Statistical Modeling and Inference",
                        "Data Visualization with Tableau/Power BI"
                    ]
                elif "developer" in job_role.lower() or "engineer" in job_role.lower() or "programming" in job_role.lower():
                    role_specific_courses = [
                        "Full Stack Web Development (Udemy/Coursera)",
                        "Cloud Certifications (AWS/Azure/GCP)",
                        "DevOps and CI/CD Pipelines",
                        "Software Architecture and Design Patterns",
                        "Agile and Scrum Methodologies",
                        "Mobile App Development"
                    ]
                elif "security" in job_role.lower() or "cyber" in job_role.lower():
                    role_specific_courses = [
                        "Certified Information Systems Security Professional (CISSP)",
                        "Certified Ethical Hacker (CEH)",
                        "CompTIA Security+",
                        "Offensive Security Certified Professional (OSCP)",
                        "Cloud Security Certifications",
                        "Security Operations and Incident Response"
                    ]
                else:
                    # Generic professional development courses
                    role_specific_courses = [
                        "LinkedIn Learning - Professional Skills Development",
                        "Coursera - Career Development Specialization",
                        "Udemy - Job Interview Skills Training",
                        "Project Management Professional (PMP)",
                        "Leadership and Management Skills",
                        "Technical Writing and Communication"
                    ]
                
                # Create a table for role-specific courses
                course_data = []
                for course in role_specific_courses:
                    course_data.append([Paragraph(f"• {clean_markdown(course)}", list_item_style)])
                
                course_table = Table(course_data, colWidths=[6*inch])
                course_table.setStyle(TableStyle([
                    ('BACKGROUND', (0, 0), (0, 0), colors.lightblue),
                    ('TEXTCOLOR', (0, 0), (0, 0), colors.black),
                    ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
                    ('FONTNAME', (0, 0), (-1, 0), 'Helvetica'),
                    ('BOTTOMPADDING', (0, 0), (-1, 0), 10),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                ]))
                
                content.append(course_table)
            
            content.append(Spacer(1, 0.2*inch))
            
            # Add footer with page numbers
            def add_page_number(canvas, doc):
                canvas.saveState()
                canvas.setFont('Helvetica', 9)
                page_num = canvas.getPageNumber()
                text = f"Page {page_num}"
                canvas.drawRightString(7.5*inch, 0.25*inch, text)
                
                # Add generation date at the bottom
                canvas.setFont('Helvetica', 9)
                date_text = f"Generated on: {datetime.datetime.now().strftime('%B %d, %Y')}"
                canvas.drawString(0.5*inch, 0.25*inch, date_text)
                
                canvas.restoreState()
            
            # Build the PDF
            doc.build(content, onFirstPage=add_page_number, onLaterPages=add_page_number)
            
            # Get the PDF from the buffer
            buffer.seek(0)
            return buffer
        
        except Exception as e:
            self._notify("error", f"Error generating simple PDF report: {str(e)}")
            import traceback
            self._notify("code", traceback.format_exc())
            return None

    def process_sections(self, analysis_text, content, normal_style, list_item_style, subheading_style, heading_style, clean_markdown):
        """Process sections of the analysis text with special handling for certain sections"""
        # Parse the markdown-like content
        sections = analysis_text.split("##")
        
        # Define sections to include in detailed analysis
        detailed_sections = [
            "Professional Profile Analysis",
            "Skills Analysis",
            "Experience Analysis",
            "Education Analysis",
            "ATS Optimization Assessment",
            "Role Alignment Analysis",
            "Job Match Analysis"
        ]
        
        # Add Detailed Analysis section
        content.append(Paragraph("Detailed Analysis", heading_style))
        content.append(Spacer(1, 0.1*inch))
        
        for section in sections:
            if not section.strip():
                continue
            
            # Extract section title and content
            lines = section.strip().split("\n")
            section_title = lines[0].strip()
            
            # Skip sections we don't want in the detailed analysis
            if section_title not in detailed_sections and section_title != "Overall Assessment":
                continue
            
            # Skip Overall Assessment as we've already included it
            if section_title == "Overall Assessment":
                continue
            
            section_content = "\n".join(lines[1:]).strip()
            
            # Add section title
            content.append(Paragraph(section_title, subheading_style))
            content.append(Spacer(1, 0.1*inch))
            
            # Process content based on section
            if section_title == "Skills Analysis":
                # Extract current and missing skills
                current_skills = []
                missing_skills = []
                
                if "Current Skills" in section_content:
                    current_part = section_content.split("Current Skills")[1]
                    if "Missing Skills" in current_part:
                        current_part = current_part.split("Missing Skills")[0]
                    
                    for line in current_part.split("\n"):
                        if line.strip() and ("-" in line or "*" in line or "•" in line):
                            skill = clean_markdown(line.replace("-", "").replace("*", "").replace("•", "").strip())
                            if skill:
                                current_skills.append(skill)
                
                if "Missing Skills" in section_content:
                    missing_part = section_content.split("Missing Skills")[1]
                    for line in missing_part.split("\n"):
                        if line.strip() and ("-" in line or "*" in line or "•" in line):
                            skill = clean_markdown(line.replace("-", "").replace("*", "").replace("•", "").strip())
                            if skill:
                                missing_skills.append(skill)
                
                # Create skills table with better formatting
                if current_skills or missing_skills:
                    # Create paragraphs for each skill to ensure proper wrapping
                    current_skill_paragraphs = [Paragraph(skill, normal_style) for skill in current_skills]
                    missing_skill_paragraphs = [Paragraph(skill, normal_style) for skill in missing_skills]
                    
                    # Make sure both lists have the same length
                    max_len = max(len(current_skill_paragraphs), len(missing_skill_paragraphs))
                    current_skill_paragraphs.extend([Paragraph("", normal_style)] * (max_len - len(current_skill_paragraphs)))
                    missing_skill_paragraphs.extend([Paragraph("", normal_style)] * (max_len - len(missing_skill_paragraphs)))
                    
                    # Create data for the table
                    data = [["Current Skills", "Missing Skills"]]
                    for i in range(max_len):
                        data.append([current_skill_paragraphs[i], missing_skill_paragraphs[i]])
                    
                    # Create the table with fixed column widths
                    table = Table(data, colWidths=[3*inch, 3*inch])
                    table.setStyle(TableStyle([
                        ('BACKGROUND', (0, 0), (1, 0), colors.lightgreen),
                        ('TEXTCOLOR', (0, 0), (1, 0), colors.black),
                        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                        ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
                        ('GRID', (0, 0), (-1, -1), 1, colors.black),
                        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                        ('LEFTPADDING', (0, 0), (-1, -1), 10),
                        ('RIGHTPADDING', (0, 0), (-1, -1), 10),
                    ]))
                    
                    content.append(table)
                
                # We no longer need to add skill proficiency outside the table
                # as it's now included in the table itself
            elif section_title == "ATS Optimization Assessment":
                # Special handling for ATS Optimization Assessment
                ats_score_line = ""
                ats_content = []
                
                # Extract ATS score if present
                for line in section_content.split("\n"):
                    if "ATS Score:" in line:
                        ats_score_line = clean_markdown(line)
                    elif line.strip():
                        # Check if it's a list item
                        if line.strip().startswith("-") or line.strip().startswith("*") or line.strip().startswith("•"):
                            ats_content.append("• " + clean_markdown(line.strip()[1:].strip()))
                        else:
                            ats_content.append(clean_markdown(line))
                
                # Add ATS score line if found
                if ats_score_line:
                    content.append(Paragraph(ats_score_line, normal_style))
                    content.append(Spacer(1, 0.1*inch))
                
                # Add the rest of the ATS content
                for para in ats_content:
                    if para.startswith("• "):
                        content.append(Paragraph(para, list_item_style))
                    else:
                        content.append(Paragraph(para, normal_style))
            else:
                # Process regular paragraphs
                paragraphs = section_content.split("\n")
                for para in paragraphs:
                    if para.strip():
                        # Check if it's a list item
                        if para.strip().startswith("-") or para.strip().startswith("*") or para.strip().startswith("•"):
                            para = "• " + clean_markdown(para.strip()[1:].strip())
                            content.append(Paragraph(para, list_item_style))
                        else:
                            content.append(Paragraph(clean_markdown(para), normal_style))
            
            content.append(Spacer(1, 0.2*inch))
        
        return content